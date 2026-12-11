// msm-front-light-read: reads the controller, never writes it (built without MSM_SMC_WRITE).
//
//   msm-front-light-read get            this Mac's front-light value, and the read-only key that mirrors the
//                                       applied level (LS0P), as one JSON line
//   msm-front-light-read model          this Mac's model, its table entry and this build's version, one JSON line
//   msm-front-light-read keys           every key: name, type, size, attributes (discovery)
//   msm-front-light-read keys --values [PREFIX]
//                                       the same plus the value of each readable, non-function key,
//                                       only for keys starting with PREFIX when given
//
// Exit: 0 ok, 2 usage, 3 model not in the table, 4 controller error.
#include <stdio.h>
#include <string.h>

#include "models.h"
#include "smc.h"
#include "version.h"

static void hex(const uint8_t *b, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) printf("%02x", b[i]);
}

static void attrs(uint8_t a, char out[8]) {
    const char *flags = "RWFCAprw";
    const uint8_t bits[] = {SMC_ATTR_READ, SMC_ATTR_WRITE, SMC_ATTR_FUNCTION, SMC_ATTR_CONST,
                            SMC_ATTR_ATOMIC, SMC_ATTR_PRIVATE_READ, 0, SMC_ATTR_PRIVATE_WRITE};
    int n = 0;
    for (int i = 0; i < 8; i++)
        if (bits[i] && (a & bits[i])) out[n++] = flags[i];
    out[n] = 0;
}

static int list_keys(smc_conn *conn, int values, const char *prefix) {
    uint32_t count = 0;
    int rc = smc_key_count(conn, &count);
    if (rc) {
        fprintf(stderr, "cannot read the key count (%d)\n", rc);
        return 4;
    }
    printf("# %u keys\n# key\ttype\tsize\tattr\tflags\tvalue\n", count);
    for (uint32_t i = 0; i < count; i++) {
        uint32_t key;
        smc_info info;
        char name[5], type[5], flags[8];
        if (smc_key_at(conn, i, &key)) continue;
        smc_key_to_text(key, name);
        if (prefix && strncmp(name, prefix, strlen(prefix))) continue;
        if (smc_get_info(conn, key, &info)) {
            printf("%s\t?\t?\t?\t?\t\n", name);
            continue;
        }
        smc_key_to_text(info.type, type);
        attrs(info.attributes, flags);
        printf("%s\t%s\t%u\t%02x\t%s\t", name, type, info.size, info.attributes, flags);
        int readable = (info.attributes & SMC_ATTR_READ) && !(info.attributes & SMC_ATTR_FUNCTION);
        if (values && readable && info.size > 0 && info.size <= 32) {
            uint8_t b[32];
            int r = smc_read(conn, key, &info, b, sizeof b);
            if (r)
                printf("err%d", r);
            else
                hex(b, info.size);
        }
        printf("\n");
    }
    return 0;
}

static int show_model(void) {
    char model[64];
    const front_light_model *m = front_light_model_for_this_mac(model, sizeof model);
    if (!m) {
        printf("{\"model\":\"%s\",\"supported\":false}\n", model);
        return 3;
    }
    printf("{\"model\":\"%s\",\"supported\":true,\"name\":\"%s\",\"key\":\"%s\",\"type\":\"%s\",\"size\":%u,"
           "\"attr\":%u,\"max\":%u,\"applied_key\":\"%s\",\"version\":%d}\n",
           model, m->name, m->key, m->type, m->size, m->attr, m->max, m->applied, MSM_FRONT_LIGHT_VERSION);
    return 0;
}

// The applied-level key as "\"<hex>\"", or null when it is missing, a function key, or not 2 bytes.
static void show_applied(smc_conn *conn, const front_light_model *m) {
    uint32_t key = smc_key_from_text(m->applied);
    smc_info info;
    uint8_t b[2];
    if (smc_get_info(conn, key, &info) || info.size != 2 || !(info.attributes & SMC_ATTR_READ) ||
        (info.attributes & SMC_ATTR_FUNCTION) || smc_read(conn, key, &info, b, sizeof b)) {
        printf("null");
        return;
    }
    printf("\"%02x%02x\"", b[0], b[1]);
}

static int show_value(smc_conn *conn) {
    char model[64];
    const front_light_model *m = front_light_model_for_this_mac(model, sizeof model);
    if (!m) {
        printf("{\"model\":\"%s\",\"supported\":false}\n", model);
        return 3;
    }
    uint32_t key = smc_key_from_text(m->key);
    smc_info info;
    uint8_t b[32];
    int rc = smc_get_info(conn, key, &info);
    if (!rc && !front_light_info_matches(m, &info)) rc = SMC_ERR_SIZE;
    if (!rc) rc = smc_read(conn, key, &info, b, sizeof b);
    if (rc) {
        printf("{\"model\":\"%s\",\"supported\":true,\"key\":\"%s\",\"error\":%d}\n", model, m->key, rc);
        return 4;
    }
    printf("{\"model\":\"%s\",\"supported\":true,\"key\":\"%s\",\"raw\":\"", model, m->key);
    hex(b, info.size);
    printf("\",\"level\":%u,\"max\":%u,\"applied_key\":\"%s\",\"applied\":", b[0], m->max, m->applied);
    show_applied(conn, m);
    printf(",\"version\":%d}\n", MSM_FRONT_LIGHT_VERSION);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) goto usage;
    if (!strcmp(argv[1], "model") && argc == 2) return show_model();
    int values = argc >= 3 && !strcmp(argv[2], "--values");
    const char *prefix = argc == 4 && values && strlen(argv[3]) <= 4 ? argv[3] : NULL;
    int keys = !strcmp(argv[1], "keys") && (argc == 2 || (values && (argc == 3 || prefix)));
    int get = !strcmp(argv[1], "get") && argc == 2;
    if (!keys && !get) goto usage;
    smc_conn *conn = NULL;
    if (smc_open(&conn)) {
        fprintf(stderr, "cannot open the controller (AppleSMC)\n");
        return 4;
    }
    int rc = keys ? list_keys(conn, values, prefix) : show_value(conn);
    smc_close(conn);
    return rc;
usage:
    fprintf(stderr, "usage: msm-front-light-read get | model | keys [--values [PREFIX]]\n");
    return 2;
}
