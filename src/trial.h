#ifndef ROLLOUT_TRIAL_H
#define ROLLOUT_TRIAL_H

#include <stdbool.h>
#include <stddef.h>

bool start_workload(const char *binary_dir, int version);
bool replace_component(const char *name, int version);
bool observe_workload(unsigned step);
void stop_workload(void);
void observe(unsigned step, const char *metric, long value);
bool worker_path(char *path, size_t capacity, const char *directory, const char *name, int version);

#endif
