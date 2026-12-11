// A pretend controller for tests: the same functions as smc.c, backed by a text file named in
// MSM_FAKE_SMC. Each line: KEY TYPE SIZE ATTR-HEX VALUE-HEX (key and type padded with '_' for spaces).
// Every write is appended to "<file>.writes" as "KEY VALUE-HEX". With MSM_FAKE_SMC_FREEZE_AFTER=N, writes
// after the first N are logged but change nothing, like a controller that ignores or overrides them.
// With MSM_FAKE_SMC_MIRROR=ABCDWXYZ, a write to key ABCD also lands in WXYZ (an applied value that follows).
// Never linked into an installed binary.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "smc.h"

#define FAKE_MAX 64

typedef struct {
    uint32_t key;
    smc_info info;
    uint8_t value[32];
} fake_key;

struct smc_conn {
    char path[1024];
    fake_key keys[FAKE_MAX];
    int count;
};

static uint32_t code(const char *text) {
    char t[5] = {0};
    for (int i = 0; i < 4 && text[i]; i++) t[i] = text[i] == '_' ? ' ' : text[i];
    return smc_key_from_text(t);
}

static fake_key *find(smc_conn *conn, uint32_t key) {
    for (int i = 0; i < conn->count; i++)
        if (conn->keys[i].key == key) return &conn->keys[i];
    return NULL;
}

int smc_open(smc_conn **out) {
    const char *path = getenv("MSM_FAKE_SMC");
    FILE *f = path ? fopen(path, "r") : NULL;
    if (!f) return SMC_ERR_OPEN;
    smc_conn *conn = calloc(1, sizeof *conn);
    snprintf(conn->path, sizeof conn->path, "%s", path);
    char name[8], type[8], hex[80];
    unsigned size, attr;
    while (conn->count < FAKE_MAX && fscanf(f, "%7s %7s %u %x %79s", name, type, &size, &attr, hex) == 5) {
        fake_key *k = &conn->keys[conn->count++];
        k->key = code(name);
        k->info.type = code(type);
        k->info.size = size;
        k->info.attributes = (uint8_t)attr;
        for (unsigned i = 0; i < size && i < 32 && hex[2 * i] && hex[2 * i + 1]; i++) {
            unsigned byte;
            sscanf(hex + 2 * i, "%2x", &byte);
            k->value[i] = (uint8_t)byte;
        }
    }
    fclose(f);
    *out = conn;
    return 0;
}

void smc_close(smc_conn *conn) { free(conn); }

int smc_key_count(smc_conn *conn, uint32_t *count) {
    *count = (uint32_t)conn->count;
    return 0;
}

int smc_key_at(smc_conn *conn, uint32_t index, uint32_t *key) {
    if (index >= (uint32_t)conn->count) return 0x84;
    *key = conn->keys[index].key;
    return 0;
}

int smc_get_info(smc_conn *conn, uint32_t key, smc_info *info) {
    fake_key *k = find(conn, key);
    if (!k) return 0x84;
    *info = k->info;
    return 0;
}

int smc_read(smc_conn *conn, uint32_t key, const smc_info *info, uint8_t *out, size_t cap) {
    fake_key *k = find(conn, key);
    if (!k) return 0x84;
    if (info->size == 0 || info->size > 32 || info->size > cap || info->size != k->info.size) return SMC_ERR_SIZE;
    memcpy(out, k->value, info->size);
    return 0;
}

#ifdef MSM_SMC_WRITE
static void save(smc_conn *conn) {
    FILE *f = fopen(conn->path, "w");
    if (!f) return;
    for (int i = 0; i < conn->count; i++) {
        char name[5], type[5];
        smc_key_to_text(conn->keys[i].key, name);
        smc_key_to_text(conn->keys[i].info.type, type);
        for (int j = 0; j < 4; j++) {
            if (name[j] == ' ') name[j] = '_';
            if (type[j] == ' ') type[j] = '_';
        }
        fprintf(f, "%s %s %u %02x ", name, type, conn->keys[i].info.size, conn->keys[i].info.attributes);
        for (uint32_t j = 0; j < conn->keys[i].info.size; j++) fprintf(f, "%02x", conn->keys[i].value[j]);
        fputc('\n', f);
    }
    fclose(f);
}

static int writes_so_far(const char *log) {
    FILE *f = fopen(log, "r");
    int lines = 0, c;
    if (!f) return 0;
    while ((c = fgetc(f)) != EOF) lines += c == '\n';
    fclose(f);
    return lines;
}

int smc_write(smc_conn *conn, uint32_t key, const smc_info *info, const uint8_t *bytes, size_t len) {
    fake_key *k = find(conn, key);
    if (!k) return 0x84;
    if (len == 0 || len > 32 || len != info->size || len != k->info.size) return SMC_ERR_SIZE;
    char log[1100];
    snprintf(log, sizeof log, "%s.writes", conn->path);
    const char *freeze = getenv("MSM_FAKE_SMC_FREEZE_AFTER");
    if (!freeze || writes_so_far(log) < atoi(freeze)) {
        memcpy(k->value, bytes, len);
        const char *mirror = getenv("MSM_FAKE_SMC_MIRROR");
        fake_key *m = mirror && strlen(mirror) == 8 && key == code(mirror) ? find(conn, code(mirror + 4)) : NULL;
        if (m && m->info.size == len) memcpy(m->value, bytes, len);
        save(conn);
    }
    FILE *f = fopen(log, "a");
    if (f) {
        char name[5];
        smc_key_to_text(key, name);
        fprintf(f, "%s ", name);
        for (size_t j = 0; j < len; j++) fprintf(f, "%02x", bytes[j]);
        fputc('\n', f);
        fclose(f);
    }
    return 0;
}
#endif
