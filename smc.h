// Access to the System Management Controller (AppleSMC) through IOKit.
//
// Reading needs no root. The write function exists only when MSM_SMC_WRITE is
// defined, which only the root helper's build does; the unprivileged reader is
// compiled without it, so it cannot write even by mistake.
#ifndef MSM_FRONT_LIGHT_SMC_H
#define MSM_FRONT_LIGHT_SMC_H

#include <stddef.h>
#include <stdint.h>

// Attribute bits the controller reports for each key.
#define SMC_ATTR_PRIVATE_WRITE 0x01
#define SMC_ATTR_PRIVATE_READ 0x02
#define SMC_ATTR_ATOMIC 0x04
#define SMC_ATTR_CONST 0x08
#define SMC_ATTR_FUNCTION 0x10
#define SMC_ATTR_WRITE 0x40
#define SMC_ATTR_READ 0x80

// Errors other than the controller's own result byte (which is 1..255).
#define SMC_ERR_OPEN -1
#define SMC_ERR_CALL -2
#define SMC_ERR_SIZE -3

typedef struct {
    uint32_t size;       // value length in bytes
    uint32_t type;       // four-character code such as 'ui8 ' or 'flt '
    uint8_t attributes;  // SMC_ATTR_* bits
} smc_info;

typedef struct smc_conn smc_conn;

int smc_open(smc_conn **out);
void smc_close(smc_conn *conn);
int smc_key_count(smc_conn *conn, uint32_t *count);
int smc_key_at(smc_conn *conn, uint32_t index, uint32_t *key);
int smc_get_info(smc_conn *conn, uint32_t key, smc_info *info);
// Reads exactly info->size bytes (at most 32) into out.
int smc_read(smc_conn *conn, uint32_t key, const smc_info *info, uint8_t *out, size_t cap);
#ifdef MSM_SMC_WRITE
int smc_write(smc_conn *conn, uint32_t key, const smc_info *info, const uint8_t *bytes, size_t len);
#endif

// 'ABCD' <-> uint32 in the controller's big-endian order. text needs 5 bytes.
uint32_t smc_key_from_text(const char *text);
void smc_key_to_text(uint32_t key, char text[5]);

#endif
