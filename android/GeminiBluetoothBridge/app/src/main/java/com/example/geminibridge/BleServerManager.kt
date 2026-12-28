package com.example.geminibridge

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothGattServer
import android.bluetooth.BluetoothGattServerCallback
import android.bluetooth.BluetoothGattService
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.content.Context
import android.os.Build
import android.os.ParcelUuid
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

@SuppressLint("MissingPermission")
class BleServerManager(
    context: Context,
    private val scope: CoroutineScope,
    private val onPromptJson: suspend (String, String) -> Unit,
    private val onLog: (String) -> Unit,
    private val onBridgeStatus: (String) -> Unit,
    private val identity: () -> BridgeIdentity,
    private val storePairing: (String, String, String) -> Unit,
    private val onPairingCode: (String, String, String?) -> Unit,
) {
    private val appContext = context.applicationContext
    private val bluetoothManager =
        appContext.getSystemService(BluetoothManager::class.java)
    private val bluetoothAdapter: BluetoothAdapter? = bluetoothManager?.adapter

    private val links = ConcurrentHashMap<String, ClientLink>()
    private val pairingCodes = PairingCodes()

    private val mtuByDevice = ConcurrentHashMap<String, Int>()
    private val connectedDevices = ConcurrentHashMap<String, BluetoothDevice>()

    /** Android takes one notification at a time, whoever it is for. */
    private val notifyMutex = Mutex()

    @Volatile
    private var notificationSent: CompletableDeferred<Unit>? = null

    private var gattServer: BluetoothGattServer? = null
    private var notifyCharacteristic: BluetoothGattCharacteristic? = null
    private var advertiseCallback: AdvertiseCallback? = null

    @Volatile
    private var lastActiveDeviceAddress: String? = null

    @Volatile
    private var advertisingActive: Boolean = false

    private val gattCallback = object : BluetoothGattServerCallback() {
        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) {
            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    connectedDevices[device.address] = device
                    lastActiveDeviceAddress = device.address
                    onLog("BLE connected: ${device.address}")
                    requestLowLatencyPhy(device)
                }

                BluetoothProfile.STATE_DISCONNECTED -> {
                    connectedDevices.remove(device.address)
                    if (lastActiveDeviceAddress == device.address) {
                        lastActiveDeviceAddress = connectedDevices.keys.firstOrNull()
                    }
                    mtuByDevice.remove(device.address)
                    links.remove(device.address)?.close()
                    onPairingCode(device.address, "", null)
                    onLog("BLE disconnected: ${device.address}")
                    if (connectedDevices.isNotEmpty()) {
                        reportLinks()
                    } else if (advertisingActive) {
                        onBridgeStatus("Advertising BLE bridge")
                    } else {
                        onBridgeStatus("BLE idle, waiting for advertising restart")
                    }
                }
            }

            if (status != BluetoothGatt.GATT_SUCCESS) {
                onLog("Connection status warning: $status")
            }
        }

        override fun onMtuChanged(device: BluetoothDevice, mtu: Int) {
            mtuByDevice[device.address] = mtu
            onLog("MTU changed (${device.address}): $mtu")
        }

        override fun onNotificationSent(device: BluetoothDevice, status: Int) {
            notificationSent?.complete(Unit)
        }

        override fun onPhyUpdate(device: BluetoothDevice, txPhy: Int, rxPhy: Int, status: Int) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
            val statusText = if (status == BluetoothGatt.GATT_SUCCESS) "ok" else "status=$status"
            onLog("PHY update (${device.address}): tx=${phyToText(txPhy)} rx=${phyToText(rxPhy)} ($statusText)")
        }

        override fun onPhyRead(device: BluetoothDevice, txPhy: Int, rxPhy: Int, status: Int) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
            val statusText = if (status == BluetoothGatt.GATT_SUCCESS) "ok" else "status=$status"
            onLog("PHY read (${device.address}): tx=${phyToText(txPhy)} rx=${phyToText(rxPhy)} ($statusText)")
        }

        override fun onDescriptorWriteRequest(
            device: BluetoothDevice,
            requestId: Int,
            descriptor: BluetoothGattDescriptor,
            preparedWrite: Boolean,
            responseNeeded: Boolean,
            offset: Int,
            value: ByteArray,
        ) {
            if (descriptor.uuid == BleConstants.cccdUuid) {
                descriptor.value = value
            }

            if (responseNeeded) {
                gattServer?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
            }
        }

        override fun onCharacteristicWriteRequest(
            device: BluetoothDevice,
            requestId: Int,
            characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean,
            responseNeeded: Boolean,
            offset: Int,
            value: ByteArray,
        ) {
            try {
                if (characteristic.uuid == BleConstants.writeCharUuid) {
                    lastActiveDeviceAddress = device.address
                    links.computeIfAbsent(device.address) { newLink(device) }.receive(value)
                }

                if (responseNeeded) {
                    gattServer?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, 0, null)
                }
            } catch (t: Throwable) {
                onLog("Write handling failed: ${t.message}")
                if (responseNeeded) {
                    gattServer?.sendResponse(
                        device,
                        requestId,
                        BluetoothGatt.GATT_FAILURE,
                        0,
                        null,
                    )
                }
            }
        }
    }

    fun start(): Result<Unit> {
        val adapter = bluetoothAdapter ?: return Result.failure(
            IllegalStateException("Bluetooth adapter not available")
        )

        if (!adapter.isEnabled) {
            return Result.failure(IllegalStateException("Bluetooth is disabled"))
        }

        val leAdvertiser = adapter.bluetoothLeAdvertiser ?: return Result.failure(
            IllegalStateException("BLE advertiser not available on this phone")
        )

        val server = bluetoothManager?.openGattServer(appContext, gattCallback)
            ?: return Result.failure(IllegalStateException("Failed to open GATT server"))

        gattServer = server
        val service = createService()
        if (!server.addService(service)) {
            server.close()
            gattServer = null
            return Result.failure(IllegalStateException("Failed to add GATT service"))
        }

        return startAdvertisingInternal(leAdvertiser)
    }

    fun stop() {
        val adapter = bluetoothAdapter
        val callback = advertiseCallback
        if (adapter != null && callback != null) {
            adapter.bluetoothLeAdvertiser?.stopAdvertising(callback)
        }
        advertiseCallback = null
        advertisingActive = false

        gattServer?.close()
        gattServer = null
        notifyCharacteristic = null
        lastActiveDeviceAddress = null
        links.keys.toList().forEach { address ->
            links.remove(address)?.close()
            onPairingCode(address, "", null)
        }
        connectedDevices.clear()
        mtuByDevice.clear()
        onBridgeStatus("BLE bridge stopped")
    }

    fun isOperational(): Boolean {
        return gattServer != null && (advertisingActive || connectedDevices.isNotEmpty())
    }

    fun ensureAdvertising(): Result<Unit> {
        if (connectedDevices.isNotEmpty()) return Result.success(Unit)
        if (advertisingActive) return Result.success(Unit)

        val adapter = bluetoothAdapter ?: return Result.failure(
            IllegalStateException("Bluetooth adapter not available")
        )
        if (!adapter.isEnabled) {
            return Result.failure(IllegalStateException("Bluetooth disabled"))
        }

        val advertiser = adapter.bluetoothLeAdvertiser ?: return Result.failure(
            IllegalStateException("BLE advertiser unavailable")
        )
        if (gattServer == null) {
            return Result.failure(IllegalStateException("GATT server is not started"))
        }

        advertiseCallback?.let { callback ->
            runCatching { advertiser.stopAdvertising(callback) }
            advertiseCallback = null
        }

        return startAdvertisingInternal(advertiser)
    }

    /** Queues a message. [droppable]: skip it if the link is behind. */
    fun sendJson(jsonMessage: String, targetAddress: String? = null, droppable: Boolean = false) {
        val address = targetAddress?.takeIf { it.isNotBlank() } ?: lastActiveDeviceAddress
        val link = address?.let { links[it] } ?: throw IllegalStateException("No connected BLE central device")
        link.sendJson(jsonMessage, droppable)
    }

    private fun newLink(device: BluetoothDevice): ClientLink {
        val mtuPayload = (mtuByDevice[device.address] ?: BleConstants.defaultAttMtu) - 3
        return ClientLink(
            identity = identity(),
            maxPacket = mtuPayload.coerceIn(BleConstants.defaultMaxPacketSize, BleConstants.maxGattAttributeValueBytes),
            scope = scope,
            codes = pairingCodes,
            write = { packet -> sendPacket(device, packet) },
            events = object : ClientLink.Events {
                override fun onMessage(json: String) {
                    scope.launch { onPromptJson(json, device.address) }
                }

                override fun onReady(computer: String) {
                    onLog("Link encrypted and verified: $computer (${device.address})")
                    reportLinks()
                }

                override fun onPaired(computerId: String, computer: String, key: String) =
                    storePairing(computerId, computer, key)

                override fun onCode(computer: String, code: String?) {
                    onPairingCode(device.address, computer, code)
                    if (code != null) onBridgeStatus("$computer vuole collegarsi: apri l'app per il codice")
                }

                override fun onRefused(reason: String) {
                    onLog("Computer refused (${device.address}): $reason")
                    scope.launch {
                        delay(REFUSAL_GRACE_MS) // let the reason reach the computer
                        gattServer?.cancelConnection(device)
                    }
                }

                override fun onNote(text: String) = onLog(text)
            },
        )
    }

    private fun reportLinks() {
        val ready = links.values.count { it.ready }
        onBridgeStatus(if (ready == 0) "In attesa del codice" else "Computer collegati: $ready (cifrato)")
    }

    private suspend fun sendPacket(device: BluetoothDevice, packet: ByteArray): Boolean = notifyMutex.withLock {
        val sent = CompletableDeferred<Unit>()
        notificationSent = sent
        if (!notifyPacket(device, packet)) return@withLock false
        withTimeoutOrNull(NOTIFY_TIMEOUT_MS) { sent.await() }
        true
    }

    private fun startAdvertisingInternal(advertiser: BluetoothLeAdvertiser): Result<Unit> {
        val callback = object : AdvertiseCallback() {
            override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
                advertisingActive = true
                onLog("BLE advertising started")
                onBridgeStatus("Advertising BLE bridge")
            }

            override fun onStartFailure(errorCode: Int) {
                val reason = advertiseErrorToText(errorCode)
                advertisingActive = errorCode == AdvertiseCallback.ADVERTISE_FAILED_ALREADY_STARTED
                onLog("BLE advertising failed: $reason")
                if (advertisingActive) {
                    onBridgeStatus("Advertising BLE bridge")
                } else {
                    onBridgeStatus("BLE advertising failed: $reason")
                }
            }
        }

        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
            .setConnectable(true)
            .setTimeout(0)
            .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_HIGH)
            .build()

        val data = AdvertiseData.Builder()
            .addServiceUuid(ParcelUuid(BleConstants.serviceUuid))
            .setIncludeDeviceName(false)
            .build()

        return runCatching {
            advertiseCallback = callback
            onBridgeStatus("Starting BLE advertising...")
            advertiser.startAdvertising(settings, data, callback)
        }
    }

    private fun createService(): BluetoothGattService {
        val service = BluetoothGattService(
            BleConstants.serviceUuid,
            BluetoothGattService.SERVICE_TYPE_PRIMARY,
        )

        val writeCharacteristic = BluetoothGattCharacteristic(
            BleConstants.writeCharUuid,
            BluetoothGattCharacteristic.PROPERTY_WRITE or BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE,
            BluetoothGattCharacteristic.PERMISSION_WRITE,
        )

        val notifyCharacteristic = BluetoothGattCharacteristic(
            BleConstants.notifyCharUuid,
            BluetoothGattCharacteristic.PROPERTY_NOTIFY,
            BluetoothGattCharacteristic.PERMISSION_READ,
        )

        val cccd = BluetoothGattDescriptor(
            BleConstants.cccdUuid,
            BluetoothGattDescriptor.PERMISSION_READ or BluetoothGattDescriptor.PERMISSION_WRITE,
        )
        notifyCharacteristic.addDescriptor(cccd)

        service.addCharacteristic(writeCharacteristic)
        service.addCharacteristic(notifyCharacteristic)
        this.notifyCharacteristic = notifyCharacteristic

        return service
    }

    private fun notifyPacket(device: BluetoothDevice, packet: ByteArray): Boolean {
        val server = gattServer ?: return false
        val characteristic = notifyCharacteristic ?: return false

        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            server.notifyCharacteristicChanged(device, characteristic, false, packet) ==
                BluetoothStatusCodes.SUCCESS
        } else {
            @Suppress("DEPRECATION")
            characteristic.value = packet
            @Suppress("DEPRECATION")
            server.notifyCharacteristicChanged(device, characteristic, false)
        }
    }

    private fun requestLowLatencyPhy(device: BluetoothDevice) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val server = gattServer ?: return
        runCatching {
            server.setPreferredPhy(
                device,
                BluetoothDevice.PHY_LE_2M_MASK,
                BluetoothDevice.PHY_LE_2M_MASK,
                BluetoothDevice.PHY_OPTION_NO_PREFERRED,
            )
            server.readPhy(device)
        }.onFailure {
            onLog("setPreferredPhy failed (${device.address}): ${it.message}")
        }
    }

    private fun phyToText(phy: Int): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return phy.toString()
        return when (phy) {
            BluetoothDevice.PHY_LE_1M -> "1M"
            BluetoothDevice.PHY_LE_2M -> "2M"
            BluetoothDevice.PHY_LE_CODED -> "CODED"
            else -> phy.toString()
        }
    }

    private fun advertiseErrorToText(errorCode: Int): String {
        return when (errorCode) {
            AdvertiseCallback.ADVERTISE_FAILED_DATA_TOO_LARGE -> "DATA_TOO_LARGE (1)"
            AdvertiseCallback.ADVERTISE_FAILED_TOO_MANY_ADVERTISERS -> "TOO_MANY_ADVERTISERS (2)"
            AdvertiseCallback.ADVERTISE_FAILED_ALREADY_STARTED -> "ALREADY_STARTED (3)"
            AdvertiseCallback.ADVERTISE_FAILED_INTERNAL_ERROR -> "INTERNAL_ERROR (4)"
            AdvertiseCallback.ADVERTISE_FAILED_FEATURE_UNSUPPORTED -> "FEATURE_UNSUPPORTED (5)"
            else -> "UNKNOWN ($errorCode)"
        }
    }

    private companion object {
        const val NOTIFY_TIMEOUT_MS = 1_000L
        const val REFUSAL_GRACE_MS = 1_500L
    }
}
