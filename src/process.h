#ifndef ROLLOUT_PROCESS_H
#define ROLLOUT_PROCESS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <sys/types.h>

bool transfer_read(int fd, void *buffer, size_t length);
bool transfer_write(int fd, const void *buffer, size_t length);
int wait_for_process(pid_t child);
int run_child(char *const argv[], FILE *output);
int run_program(char *const argv[], FILE *output, unsigned timeout_seconds);

#endif
