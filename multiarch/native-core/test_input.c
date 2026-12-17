/* Exercise the exact Xenoid command handler with an anonymous memory file.
 * The test never opens uinput, contacts inputd, or sends a gesture to a UI. */
#define main xenoid_input_main
#include "xenoid_input.c"
#undef main
#include <sys/mman.h>

static int check(char *command, int expected, FILE *log) {
    int fd = memfd_create("input-events", MFD_CLOEXEC);
    if (fd < 0) return 1;
    int code = handle_command(&fd, log, command);
    if (code != expected || lseek(fd, 0, SEEK_SET) != 0) return 2;
    struct input_event event;
    int down = 0, up = 0, frames = 0, count = 0;
    ssize_t n;
    while ((n = read(fd, &event, sizeof(event))) > 0) {
        if (n != (ssize_t)sizeof(event)) return 3;
        count++;
        if (event.type == EV_KEY && event.code == BTN_TOUCH) {
            if (event.value == 1 && !up) down++;
            else if (event.value == 0 && down) up++;
            else return 4;
        }
        if (event.type == EV_SYN && event.code == SYN_REPORT) frames++;
    }
    if (n < 0 || close(fd)) return 5;
    if (expected) return count == 0 ? 0 : 6;
    return down == 1 && up == 1 && frames >= 2 ? 0 : 7;
}

int main(void) {
    char cases[][48] = {"tap 5 10", "swipe 15 20 30 40 100", "tap -1 3",
                        "swipe 1 1 1 1 300", "swipe 1 2 3 4 0", "tap text 2"};
    FILE *log = fopen("/dev/null", "w");
    if (!log) return 1;
    reset_profile();
    for (size_t i = 0; i < sizeof(cases) / sizeof(*cases); i++) {
        int rc = check(cases[i], i < 2 ? 0 : 64, log);
        if (rc) {
            fprintf(stderr, "input case %zu failed at check %d\n", i, rc);
            return 1;
        }
    }
    fclose(log);
    puts("PASS input command handler, 6 in-memory event cases");
    return 0;
}
