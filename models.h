// The one table of Macs this tool may touch: model identifier -> the front light's controller key.
//
// A model that is not listed is refused by every part of the tool, the root helper included.
// An entry is added only after the key was found read-only on that model and reviewed; any other
// key needs a new review.
// Value layout: two bytes, both set to the level (0 = off, max = full brightness).
#ifndef MSM_FRONT_LIGHT_MODELS_H
#define MSM_FRONT_LIGHT_MODELS_H

#include <string.h>
#include <sys/sysctl.h>

#include "smc.h"

typedef struct {
    const char *model;  // sysctl hw.model, exact match
    const char *name;   // what it is, for status lines
    char key[5];        // the controller key: the only one the helper writes
    char type[5];       // the key's type as the controller reports it
    uint8_t size;       // value length, always 2
    uint8_t attr;       // the exact attribute byte the controller reports for the key
    uint8_t max;        // full brightness
    char applied[5];    // a read-only key that mirrors the applied level; the reader shows it, nothing writes it
} front_light_model;

static const front_light_model FRONT_LIGHT_MODELS[] = {
#include "models.inc"
    {0},  // end marker, so an empty table still compiles
};

static const size_t FRONT_LIGHT_MODEL_COUNT = sizeof FRONT_LIGHT_MODELS / sizeof FRONT_LIGHT_MODELS[0];

static inline const front_light_model *front_light_model_named(const char *model) {
    for (size_t i = 0; i < FRONT_LIGHT_MODEL_COUNT; i++)
        if (FRONT_LIGHT_MODELS[i].model && !strcmp(FRONT_LIGHT_MODELS[i].model, model))
            return &FRONT_LIGHT_MODELS[i];
    return NULL;
}

// Fills model (at least 64 bytes) with this Mac's identifier and returns its entry, or NULL.
static inline const front_light_model *front_light_model_for_this_mac(char *model, size_t cap) {
    size_t len = cap;
    model[0] = 0;
    if (sysctlbyname("hw.model", model, &len, NULL, 0) != 0 || len == 0 || len >= cap) {
        model[0] = 0;
        return NULL;
    }
    model[cap - 1] = 0;
    return front_light_model_named(model);
}

// The controller must report exactly the reviewed type, size and attribute byte before anything reads
// or writes the key.
static inline int front_light_info_matches(const front_light_model *m, const smc_info *info) {
    return info->size == m->size && info->type == smc_key_from_text(m->type) && info->attributes == m->attr;
}

#endif
