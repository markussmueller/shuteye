// The protocol and build version of msm-front-light. The helper names it, with its key, in every answer,
// and the CLI refuses to write through a helper or read through a reader of another version.
// Bump it with every change to a C file; helper.sha256 changes then too.
#ifndef MSM_FRONT_LIGHT_VERSION
#define MSM_FRONT_LIGHT_VERSION 2
#endif
