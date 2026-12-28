//! JNI side of `NativeCore.kt`. A session is a boxed `Session` passed around
//! as a `long`; `CoreSession.kt` makes sure only one thread uses it at a time
//! and never after `drop`.

use airbridge_protocol::ffi::{encode_event, run_op};
use airbridge_protocol::{Config, Session};
use jni::objects::{JByteArray, JObject};
use jni::sys::{jbyteArray, jint, jlong};
use jni::JNIEnv;

fn fail(env: &mut JNIEnv, message: String) {
    let _ = env.throw_new("java/lang/IllegalStateException", message);
}

fn give(env: &mut JNIEnv, bytes: Option<Vec<u8>>) -> jbyteArray {
    bytes.and_then(|b| env.byte_array_from_slice(&b).ok()).map_or(std::ptr::null_mut(), |a| a.into_raw())
}

/// # Safety
/// `handle` must come from `create` and not have been dropped.
unsafe fn session<'a>(handle: jlong) -> &'a mut Session {
    &mut *(handle as *mut Session)
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_create(mut env: JNIEnv, _: JObject, config: JByteArray) -> jlong {
    let text = env.convert_byte_array(&config).unwrap_or_default();
    match Config::from_json(&String::from_utf8_lossy(&text)) {
        Ok(cfg) => Box::into_raw(Box::new(Session::new(cfg))) as jlong,
        Err(e) => {
            fail(&mut env, e);
            0
        }
    }
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_drop(_: JNIEnv, _: JObject, handle: jlong) {
    if handle != 0 {
        drop(unsafe { Box::from_raw(handle as *mut Session) });
    }
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_call(
    mut env: JNIEnv, _: JObject, handle: jlong, op: jint, now: jlong, data: JByteArray,
) {
    let data = env.convert_byte_array(&data).unwrap_or_default();
    if let Err(e) = run_op(unsafe { session(handle) }, op as u32, now.max(0) as u64, &data) {
        fail(&mut env, e);
    }
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_pollPacket(mut env: JNIEnv, _: JObject, handle: jlong, now: jlong) -> jbyteArray {
    let packet = unsafe { session(handle) }.poll_packet(now.max(0) as u64);
    give(&mut env, packet)
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_pollEvent(mut env: JNIEnv, _: JObject, handle: jlong) -> jbyteArray {
    let event = unsafe { session(handle) }.poll_event().map(encode_event);
    give(&mut env, event)
}

#[no_mangle]
pub extern "system" fn Java_com_example_geminibridge_NativeCore_pendingPackets(_: JNIEnv, _: JObject, handle: jlong) -> jint {
    unsafe { session(handle) }.pending_packets() as jint
}
