#ifndef ROLLOUT_SPOOL_PIPELINE_H
#define ROLLOUT_SPOOL_PIPELINE_H

#include <stdbool.h>

void start_pipeline(const char *directory, int version);
bool replace_stage(const char *name, int version);
bool observe_pipeline(const char *binaries, char *spool, unsigned step);
void stop_pipeline(void);

#endif
