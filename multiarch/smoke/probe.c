/* A static native int calculate(int) entry point needs only two opaque JNI
 * pointers and a 32-bit jint. No SDK headers, libc, or other imports needed.
 * The challenge comes from an intent extra supplied for this specific run.
 */
_Static_assert(sizeof(int) == 4, "JNI requires 32-bit ints");

__attribute__((visibility("default")))
int Java_dev_xenoid_smoke_Probe_calculate(void *env, void *clazz, int challenge) {
    (void)env;
    (void)clazz;
    return (int)(((unsigned)challenge * 37u + 314159u) ^ 74591u);
}
