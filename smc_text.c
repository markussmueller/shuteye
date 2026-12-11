// Controller key names: four ASCII characters packed big-endian into 32 bits.
#include "smc.h"

uint32_t smc_key_from_text(const char *text) {
    uint32_t key = 0;
    int ended = 0;
    for (int i = 0; i < 4; i++) {
        char ch = ended ? 0 : text[i];
        if (!ch) ended = 1;
        key = key << 8 | (uint8_t)(ch ? ch : ' ');  // short names are padded with spaces, as the controller does
    }
    return key;
}

void smc_key_to_text(uint32_t key, char text[5]) {
    for (int i = 0; i < 4; i++) text[i] = (char)(key >> (24 - 8 * i));
    text[4] = 0;
}
