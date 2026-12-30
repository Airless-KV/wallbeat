/* Ultra-fast (<1ms) Unix-socket IPC trigger for Wallbeat Hyprland keybinds.
 * Avoids spawning a Python interpreter on every key-repeat event.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: wallbeat-ipc <command>\n");
        return 2;
    }

    const char *runtime = getenv("XDG_RUNTIME_DIR");
    if (!runtime || !runtime[0]) {
        runtime = "/tmp";
    }

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    int n = snprintf(addr.sun_path, sizeof(addr.sun_path), "%s/wallbeat/wallbeat.sock", runtime);
    if (n <= 0 || (size_t)n >= sizeof(addr.sun_path)) {
        return 1;
    }

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        return 1;
    }

    struct timeval tv = { .tv_sec = 1, .tv_usec = 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        close(fd);
        return 1;
    }

    char payload[256];
    int len = snprintf(payload, sizeof(payload), "{\"cmd\":\"%s\",\"args\":{}}\n", argv[1]);
    if (len > 0 && (size_t)len < sizeof(payload)) {
        ssize_t ignored = write(fd, payload, (size_t)len);
        (void)ignored;
        char resp[256];
        ssize_t r = read(fd, resp, sizeof(resp) - 1);
        (void)r;
    }

    close(fd);
    return 0;
}
