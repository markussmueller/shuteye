// The real controller: AppleSMC's user client, struct call 2, one 80-byte
// parameter block in and out. The command byte (data8) picks the operation.
#include "smc.h"

#include <IOKit/IOKitLib.h>
#include <stdlib.h>
#include <string.h>

enum {
    SMC_SELECTOR = 2,      // the user client's only struct method
    SMC_CMD_READ = 5,
    SMC_CMD_AT_INDEX = 8,
    SMC_CMD_INFO = 9,
};

typedef struct {
    uint8_t major, minor, build, reserved;
    uint16_t release;
} smc_vers;

typedef struct {
    uint16_t version, length;
    uint32_t cpu, gpu, mem;
} smc_limits;

typedef struct {
    uint32_t size;
    uint32_t type;
    uint8_t attributes;
} smc_raw_info;

typedef struct {
    uint32_t key;
    smc_vers vers;
    smc_limits limits;
    smc_raw_info info;
    uint8_t result;
    uint8_t status;
    uint8_t command;
    uint32_t index;
    uint8_t bytes[32];
} smc_param;

_Static_assert(sizeof(smc_param) == 80, "AppleSMC expects an 80-byte parameter block");

struct smc_conn {
    io_connect_t port;
};

int smc_open(smc_conn **out) {
    io_service_t service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleSMC"));
    if (!service) return SMC_ERR_OPEN;
    io_connect_t port = 0;
    kern_return_t kr = IOServiceOpen(service, mach_task_self(), 0, &port);
    IOObjectRelease(service);
    if (kr != KERN_SUCCESS) return SMC_ERR_OPEN;
    smc_conn *conn = calloc(1, sizeof *conn);
    if (!conn) {
        IOServiceClose(port);
        return SMC_ERR_OPEN;
    }
    conn->port = port;
    *out = conn;
    return 0;
}

void smc_close(smc_conn *conn) {
    if (!conn) return;
    IOServiceClose(conn->port);
    free(conn);
}

static int call(smc_conn *conn, const smc_param *in, smc_param *out) {
    size_t out_size = sizeof *out;
    memset(out, 0, sizeof *out);
    kern_return_t kr = IOConnectCallStructMethod(conn->port, SMC_SELECTOR, in, sizeof *in, out, &out_size);
    if (kr != KERN_SUCCESS || out_size != sizeof *out) return SMC_ERR_CALL;
    return out->result;  // 0 = done; the controller's error code otherwise (0x84 = no such key)
}

int smc_get_info(smc_conn *conn, uint32_t key, smc_info *info) {
    smc_param in = {0}, out;
    in.key = key;
    in.command = SMC_CMD_INFO;
    int rc = call(conn, &in, &out);
    if (rc) return rc;
    info->size = out.info.size;
    info->type = out.info.type;
    info->attributes = out.info.attributes;
    return 0;
}

int smc_read(smc_conn *conn, uint32_t key, const smc_info *info, uint8_t *dst, size_t cap) {
    if (info->size == 0 || info->size > 32 || info->size > cap) return SMC_ERR_SIZE;
    smc_param in = {0}, out;
    in.key = key;
    in.info.size = info->size;
    in.command = SMC_CMD_READ;
    int rc = call(conn, &in, &out);
    if (rc) return rc;
    memcpy(dst, out.bytes, info->size);
    return 0;
}

int smc_key_count(smc_conn *conn, uint32_t *count) {
    uint32_t key = smc_key_from_text("#KEY");
    smc_info info;
    int rc = smc_get_info(conn, key, &info);
    if (rc) return rc;
    if (info.size != 4) return SMC_ERR_SIZE;
    uint8_t b[4];
    rc = smc_read(conn, key, &info, b, sizeof b);
    if (rc) return rc;
    *count = (uint32_t)b[0] << 24 | (uint32_t)b[1] << 16 | (uint32_t)b[2] << 8 | b[3];
    return 0;
}

int smc_key_at(smc_conn *conn, uint32_t index, uint32_t *key) {
    smc_param in = {0}, out;
    in.command = SMC_CMD_AT_INDEX;
    in.index = index;
    int rc = call(conn, &in, &out);
    if (rc) return rc;
    *key = out.key;
    return 0;
}

#ifdef MSM_SMC_WRITE
enum { SMC_CMD_WRITE = 6 };

int smc_write(smc_conn *conn, uint32_t key, const smc_info *info, const uint8_t *bytes, size_t len) {
    if (len == 0 || len > 32 || len != info->size) return SMC_ERR_SIZE;
    smc_param in = {0}, out;
    in.key = key;
    in.info.size = info->size;
    in.command = SMC_CMD_WRITE;
    memcpy(in.bytes, bytes, len);
    return call(conn, &in, &out);
}
#endif
