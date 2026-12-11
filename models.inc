// One entry per line; msm-front-light and the tests read this file too.
// model       name                          key     type    size attr  max  applied (read-only signal)
// Key LS0C (front light PWM channel 0) on both, found read-only on 10 Dec 2026 and reviewed: the only candidate.
// Any other key needs a new review. attr is the exact attribute byte the controller reports (c4 = read, write, atomic).
// Each model stays unconfirmed in msm-front-light until its trial was confirmed by eye on that Mac.
{"Mac17,14", "Mac Studio (M5 Max, 2026)", "LS0C", "ui16", 2, 0xc4, 255, "LS0P"},
{"Mac16,10", "Mac mini (M4, 2024)",       "LS0C", "ui16", 2, 0xc4, 255, "LS0P"},
