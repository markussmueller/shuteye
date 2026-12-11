// msm-front-light-helper: the only part of msm-front-light that runs as root.
//
// It can do exactly one thing: set this Mac's front light to a level from 0 to the model's maximum.
// The controller key comes from its own compiled-in table (models.inc) for the model it detects;
// nothing a caller sends can name a key, a size or raw bytes.
//
// launchd starts it on demand (LaunchDaemon msm.front-light-helper) and hands it the listening socket
// /var/run/msm-front-light.sock, which launchd creates owned by the allowed user with mode 0600.
// Each connection gets one answer; after 10 idle seconds the helper exits. No network; it writes no file.
// It logs one line per refusal and per write to the system log (syslog, process msm-front-light-helper).
//
//   request (one line, at most 15 bytes)   answer (one line; every answer ends with the key and the version)
//   get                                     ok <raw hex> key=LS0C v=2   the key's current two bytes
//   set <level>                             ok <raw hex> key=LS0C v=2   level: decimal 0..max, nothing else
//   anything else                           err <reason> key=LS0C v=2
//
// Refused before anything is read or written: a peer whose uid is not --allow-uid, a model not in the
// table (answered with key=????, so launchd does not relaunch it in a loop), and a key whose type, size
// or attribute byte differ from the table.
//
// Usage (from the LaunchDaemon plist only): msm-front-light-helper --allow-uid <uid>
// Test builds (MSM_FRONT_LIGHT_TEST, linked with fake_smc.c) also take --test-socket PATH --test-model MODEL
// and log to stderr.
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#ifndef MSM_FRONT_LIGHT_TEST
#include <launch.h>
#endif

#ifndef MSM_SMC_WRITE
#error "the helper is built with -DMSM_SMC_WRITE (see build.sh)"
#endif
#include "models.h"
#include "smc.h"
#include "version.h"

#ifndef IDLE_EXIT_MS
#define IDLE_EXIT_MS 10000  // test builds pass a shorter one
#endif
#define REQUEST_MAX 15
#define REQUEST_DEADLINE_MS 2000  // the whole request line must arrive within this, however it is split

static uid_t allowed_uid = (uid_t)-1;
static const front_light_model *entry;  // NULL on a Mac not in the table: every request is answered with err
static char model[64];

__attribute__((format(printf, 1, 2))) static void logline(const char *fmt, ...) {
    char text[160];
    va_list args;
    va_start(args, fmt);
    vsnprintf(text, sizeof text, fmt, args);
    va_end(args);
#ifdef MSM_FRONT_LIGHT_TEST
    fprintf(stderr, "%s\n", text);
#else
    syslog(LOG_NOTICE, "%s", text);
#endif
}

// "set 0".."set 255": digits only, no sign, no leading zeros beyond a lone "0", at most 3 digits.
static int parse_level(const char *text, unsigned *level) {
    size_t n = strlen(text);
    if (n == 0 || n > 3 || (n > 1 && text[0] == '0')) return -1;
    unsigned v = 0;
    for (size_t i = 0; i < n; i++) {
        if (text[i] < '0' || text[i] > '9') return -1;
        v = v * 10 + (unsigned)(text[i] - '0');
    }
    if (v > entry->max) return -1;
    *level = v;
    return 0;
}

// Every answer: "<ok|err> <text> key=<key> v=<version>\n".
static void answer(int fd, const char *status, const char *text) {
    char line[96];
    int n = snprintf(line, sizeof line, "%s %s key=%s v=%d\n", status, text, entry ? entry->key : "????",
                     MSM_FRONT_LIGHT_VERSION);
    if (n > 0) (void)!write(fd, line, (size_t)n < sizeof line ? (size_t)n : sizeof line - 1);
}

static void answer_bytes(int fd, const uint8_t b[2]) {
    char hex[8];
    snprintf(hex, sizeof hex, "%02x%02x", b[0], b[1]);
    answer(fd, "ok", hex);
}

// Opens the controller and checks the key against the table (type, size, exact attribute byte)
// before any read or write.
static int open_checked(smc_conn **conn, smc_info *info) {
    if (smc_open(conn)) return -1;
    if (smc_get_info(*conn, smc_key_from_text(entry->key), info) || !front_light_info_matches(entry, info)) {
        smc_close(*conn);
        return -1;
    }
    return 0;
}

static long long now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (long long)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

// Reads one request line into line (REQUEST_MAX + 2 bytes); 0 when it is exactly one line of printable text.
static int read_request(int fd, char *line) {
    long long deadline = now_ms() + REQUEST_DEADLINE_MS;
    size_t used = 0;
    while (used < REQUEST_MAX + 1) {
        long long left = deadline - now_ms();
        struct pollfd p = {.fd = fd, .events = POLLIN};
        if (left <= 0 || poll(&p, 1, (int)left) <= 0) return -1;
        ssize_t got = read(fd, line + used, REQUEST_MAX + 1 - used);
        if (got <= 0) break;
        used += (size_t)got;
        if (memchr(line, '\n', used)) break;
    }
    line[used] = 0;
    char *end = memchr(line, '\n', used);
    if (!end || (size_t)(end - line) > REQUEST_MAX || end != line + used - 1) return -1;
    *end = 0;
    for (char *c = line; c < end; c++)
        if (*c < 0x20 || *c > 0x7e) return -1;  // plain printable text only: no NUL, no control bytes
    return 0;
}

static void handle(int fd) {
    uid_t uid = (uid_t)-1;
    gid_t gid;
    if (getpeereid(fd, &uid, &gid) != 0 || uid != allowed_uid) {
        logline("refused a caller with uid %u", (unsigned)uid);
        answer(fd, "err", "not allowed");
        return;
    }
    if (!entry) {
        answer(fd, "err", "this Mac is not in the table");
        return;
    }

    char line[REQUEST_MAX + 2];
    unsigned level = 0;
    int ok = read_request(fd, line) == 0;
    int is_get = ok && !strcmp(line, "get");
    int is_set = ok && !strncmp(line, "set ", 4) && parse_level(line + 4, &level) == 0;
    if (!is_get && !is_set) {
        answer(fd, "err", "bad request");
        return;
    }

    smc_conn *conn;
    smc_info info;
    if (open_checked(&conn, &info)) {
        logline("controller key %s does not match the table, refusing", entry->key);
        answer(fd, "err", "controller key does not match the table");
        return;
    }
    uint32_t key = smc_key_from_text(entry->key);
    uint8_t now[2], want[2] = {(uint8_t)level, (uint8_t)level};
    if (smc_read(conn, key, &info, now, sizeof now)) {
        smc_close(conn);
        answer(fd, "err", "read failed");
        return;
    }
    if (is_get || (now[0] == want[0] && now[1] == want[1])) {
        smc_close(conn);
        answer_bytes(fd, now);
        return;
    }
    int rc = smc_write(conn, key, &info, want, sizeof want);
    uint8_t back[2] = {0, 0};
    if (!rc) rc = smc_read(conn, key, &info, back, sizeof back);
    smc_close(conn);
    if (rc) {
        logline("write of level %u to %s failed (%d)", level, entry->key, rc);
        answer(fd, "err", "write failed");
    } else {
        logline("set %s from %02x%02x to level %u, reads %02x%02x", entry->key, now[0], now[1], level, back[0],
                back[1]);
        answer_bytes(fd, back);
    }
    usleep(100 * 1000);  // at most ten write attempts a second, whatever a caller sends
}

static void serve(int listener) {
    for (;;) {
        struct pollfd p = {.fd = listener, .events = POLLIN};
        int ready = poll(&p, 1, IDLE_EXIT_MS);
        if (ready == 0) return;
        if (ready < 0) {
            if (errno == EINTR) continue;
            return;
        }
        int fd = accept(listener, NULL, NULL);  // the listener is non-blocking: a vanished caller can't stall us
        if (fd < 0) continue;
        fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK);
        struct timeval two = {.tv_sec = 2};
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &two, sizeof two);
        int one = 1;
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
        handle(fd);
        close(fd);
    }
}

static int parse_uid(const char *text, uid_t *uid) {
    char *end;
    errno = 0;
    long v = strtol(text, &end, 10);
    if (errno || *end || end == text || v < 1 || v > 65535) return -1;  // never root
    *uid = (uid_t)v;
    return 0;
}

#ifdef MSM_FRONT_LIGHT_TEST
static int test_listener(const char *path) {
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (fd < 0 || strlen(path) >= sizeof addr.sun_path) return -1;
    strcpy(addr.sun_path, path);
    unlink(path);
    if (bind(fd, (struct sockaddr *)&addr, sizeof addr) || listen(fd, 4)) return -1;
    return fd;
}
#endif

int main(int argc, char **argv) {
#ifdef MSM_FRONT_LIGHT_TEST
    const char *test_socket = NULL, *test_model = NULL;
#else
    openlog("msm-front-light-helper", LOG_PID, LOG_DAEMON);
#endif
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--allow-uid") && i + 1 < argc && parse_uid(argv[i + 1], &allowed_uid) == 0) {
            i++;
#ifdef MSM_FRONT_LIGHT_TEST
        } else if (!strcmp(argv[i], "--test-socket") && i + 1 < argc) {
            test_socket = argv[++i];
        } else if (!strcmp(argv[i], "--test-model") && i + 1 < argc) {
            test_model = argv[++i];
#endif
        } else {
            fprintf(stderr, "usage: msm-front-light-helper --allow-uid <uid>\n");
            return 2;
        }
    }
    if (allowed_uid == (uid_t)-1) {
        fprintf(stderr, "usage: msm-front-light-helper --allow-uid <uid>\n");
        return 2;
    }

#ifdef MSM_FRONT_LIGHT_TEST
    if (test_model) {
        snprintf(model, sizeof model, "%s", test_model);
        entry = front_light_model_named(model);
    } else
#endif
        entry = front_light_model_for_this_mac(model, sizeof model);
    if (!entry) logline("model %s is not in the table: answering every request with err", model[0] ? model : "unknown");

    int listener = -1;
#ifdef MSM_FRONT_LIGHT_TEST
    listener = test_socket ? test_listener(test_socket) : -1;
#else
    int *fds = NULL;
    size_t count = 0;
    if (launch_activate_socket("Listener", &fds, &count) == 0 && count == 1) listener = fds[0];
    free(fds);
#endif
    if (listener < 0) {
        logline("no listening socket");
        return 4;
    }
    fcntl(listener, F_SETFL, fcntl(listener, F_GETFL) | O_NONBLOCK);
    serve(listener);
    return entry ? 0 : 3;
}
