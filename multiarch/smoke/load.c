/* Smoke-test an Android library's imports and public entry point.
 * Run in an isolated shell process, never in the Android service manager. */
#include <dlfcn.h>
#include <stdio.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 3 || getuid() != 2000) {
        fputs("Expected Android shell and arguments ./library.so symbol\n", stderr);
        return 2;
    }
    void *lib = dlopen(argv[1], RTLD_LOCAL | RTLD_NOW);
    if (!lib) {
        fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    dlerror();
    void *symbol = dlsym(lib, argv[2]);
    const char *error = dlerror();
    if (error || !symbol) {
        fprintf(stderr, "%s\n", error ? error : "null symbol");
        return 1;
    }
    printf("PASS %s %s\n", argv[1], argv[2]);
    return dlclose(lib) != 0;
}
