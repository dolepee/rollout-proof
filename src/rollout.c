#include "process.h"

#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>
#include <unistd.h>

enum { MAX_COMPONENTS = 4, MAX_ORDERS = 24, MAX_METRICS = 24, NAME_SIZE = 40, TIMEOUT_SECONDS = 15 };
enum verdict { VERIFIED, BLOCKED, INCONCLUSIVE };

struct metric {
    char name[NAME_SIZE];
    long value;
};

struct manifest {
    char name[NAME_SIZE];
    char adapter[PATH_MAX];
    char components[MAX_COMPONENTS][NAME_SIZE];
    struct metric required[MAX_METRICS];
    unsigned component_count;
    unsigned required_count;
    bool prune_prefixes;
};

struct observations {
    struct metric metrics[MAX_METRICS];
    unsigned count;
};

struct rejection {
    unsigned order[MAX_COMPONENTS];
    unsigned step;
    const struct metric *requirement;
    long observed;
};

struct search {
    struct manifest *manifest;
    const char *direction;
    unsigned order[MAX_COMPONENTS];
    char verified_order[MAX_COMPONENTS * NAME_SIZE];
    unsigned verified;
    unsigned blocked;
    unsigned inconclusive;
    unsigned pruned;
    struct rejection rejections[MAX_ORDERS];
    unsigned rejection_count;
};

static bool valid_name(const char *name)
{
    if (!*name) {
        return false;
    }
    for (const unsigned char *ch = (const unsigned char *)name; *ch; ++ch) {
        if (!isalnum(*ch) && *ch != '_' && *ch != '-') {
            return false;
        }
    }
    return true;
}

static const struct metric *find_metric(const struct metric *metrics, unsigned count, const char *name)
{
    for (unsigned index = 0; index < count; ++index) {
        if (strcmp(metrics[index].name, name) == 0) {
            return &metrics[index];
        }
    }
    return NULL;
}

static int find_component(const struct manifest *manifest, const char *name)
{
    for (unsigned index = 0; index < manifest->component_count; ++index) {
        if (strcmp(manifest->components[index], name) == 0) {
            return (int)index;
        }
    }
    return -1;
}

static bool resolve_adapter(char *path, const char *manifest_path, const char *adapter)
{
    char full[PATH_MAX];
    const char *last_slash = strrchr(manifest_path, '/');
    int length = adapter[0] == '/'
        ? snprintf(full, sizeof(full), "%s", adapter)
        : snprintf(full, sizeof(full), "%.*s%s", (int)(last_slash - manifest_path + 1), manifest_path, adapter);
    return length > 0 && (size_t)length < sizeof(full) && realpath(full, path) && access(path, X_OK) == 0;
}

static bool parse_count(const char *input, long *value)
{
    char *end;
    errno = 0;
    long number = strtol(input, &end, 10);
    if (errno || input == end || *end || number < 0) {
        return false;
    }
    *value = number;
    return true;
}

static bool parse_directive(struct manifest *manifest, const char *path, char *line)
{
    const char *space = " \t\r\n";
    char *context;
    const char *key = strtok_r(line, space, &context);
    if (!key || key[0] == '#') {
        return true;
    }
    const char *value = strtok_r(NULL, space, &context);
    const char *detail = strtok_r(NULL, space, &context);
    if (!value || strtok_r(NULL, space, &context)) {
        return false;
    }
    if (strcmp(key, "adapter") == 0) {
        return !detail && !manifest->adapter[0] && resolve_adapter(manifest->adapter, path, value);
    }
    if (strcmp(key, "prune") == 0 && !detail && !manifest->prune_prefixes &&
        strcmp(value, "deterministic-prefixes") == 0) {
        manifest->prune_prefixes = true;
        return true;
    }
    if (strlen(value) >= NAME_SIZE || !valid_name(value)) {
        return false;
    }
    if (strcmp(key, "name") == 0 && !detail && !manifest->name[0]) {
        strcpy(manifest->name, value);
        return true;
    }
    if (strcmp(key, "component") == 0 && !detail && manifest->component_count < MAX_COMPONENTS &&
        find_component(manifest, value) == -1) {
        strcpy(manifest->components[manifest->component_count++], value);
        return true;
    }
    if (strcmp(key, "expect") == 0 && detail && manifest->required_count < MAX_METRICS &&
        !find_metric(manifest->required, manifest->required_count, value)) {
        long expected;
        if (!parse_count(detail, &expected)) {
            return false;
        }
        struct metric *metric = &manifest->required[manifest->required_count++];
        strcpy(metric->name, value);
        metric->value = expected;
        return true;
    }
    return false;
}

static bool read_manifest(struct manifest *manifest, const char *filename)
{
    char path[PATH_MAX];
    if (!realpath(filename, path)) {
        perror(filename);
        return false;
    }
    FILE *file = fopen(path, "r");
    if (!file) {
        perror(path);
        return false;
    }
    char line[PATH_MAX];
    unsigned row = 0;
    bool valid = true;
    while (fgets(line, sizeof(line), file)) {
        ++row;
        if (!strchr(line, '\n') && !feof(file)) {
            valid = false;
            break;
        }
        if (!parse_directive(manifest, path, line)) {
            valid = false;
            break;
        }
    }
    valid = valid && !ferror(file) && manifest->name[0] && manifest->adapter[0] &&
        manifest->component_count >= 2 && manifest->required_count > 0;
    fclose(file);
    if (!valid) {
        fprintf(stderr, "%s:%u: invalid or incomplete workload manifest\n", filename, row);
    }
    return valid;
}

static bool read_observations(FILE *input, struct observations steps[], unsigned step_count)
{
    char line[160];
    rewind(input);
    while (fgets(line, sizeof(line), input)) {
        long step, value;
        char index[32], name[NAME_SIZE], number[32], extra;
        if (sscanf(line, "%31s %39s %31s %c", index, name, number, &extra) != 3 ||
            !parse_count(index, &step) || step >= (long)step_count || !valid_name(name) || !parse_count(number, &value) ||
            steps[step].count == MAX_METRICS ||
            find_metric(steps[step].metrics, steps[step].count, name)) {
            return false;
        }
        struct metric *metric = &steps[step].metrics[steps[step].count++];
        strcpy(metric->name, name);
        metric->value = value;
    }
    return !ferror(input);
}

static const char *verdict_name(enum verdict verdict)
{
    switch (verdict) {
    case VERIFIED: return "verified";
    case BLOCKED: return "blocked";
    case INCONCLUSIVE: return "inconclusive";
    }
    return "inconclusive";
}

static void describe_order(const struct manifest *manifest, const unsigned indices[], unsigned count, char *order)
{
    for (unsigned index = 0; index < count; ++index) {
        if (index > 0) {
            *order++ = ',';
        }
        const char *name = manifest->components[indices[index]];
        size_t length = strlen(name);
        memcpy(order, name, length);
        order += length;
    }
    *order = '\0';
}

static void print_metrics(const struct metric *metrics, unsigned count)
{
    putchar('{');
    for (unsigned index = 0; index < count; ++index) {
        printf("%s\"%s\":%ld", index ? "," : "", metrics[index].name, metrics[index].value);
    }
    putchar('}');
}

static enum verdict evaluate_step(const struct manifest *manifest, const struct observations *step,
                                  const char **failed)
{
    for (unsigned index = 0; index < manifest->required_count; ++index) {
        const char *name = manifest->required[index].name;
        if (!find_metric(step->metrics, step->count, name)) {
            *failed = name;
            return INCONCLUSIVE;
        }
    }
    for (unsigned index = 0; index < manifest->required_count; ++index) {
        const struct metric *expected = &manifest->required[index];
        const struct metric *actual = find_metric(step->metrics, step->count, expected->name);
        if (actual->value != expected->value) {
            *failed = expected->name;
            return BLOCKED;
        }
    }
    return VERIFIED;
}

static enum verdict run_trial(struct search *search, const char *order, struct rejection *rejection)
{
    struct manifest *manifest = search->manifest;
    unsigned count = manifest->component_count;
    char *arguments[MAX_COMPONENTS + 3] = {manifest->adapter, (char *)search->direction};
    for (unsigned index = 0; index < count; ++index) {
        arguments[index + 2] = manifest->components[search->order[index]];
    }
    FILE *capture = tmpfile();
    if (!capture) {
        perror("capture workload observations");
        return INCONCLUSIVE;
    }
    struct observations steps[MAX_COMPONENTS + 1] = {0};
    int status = run_program(arguments, capture, TIMEOUT_SECONDS);
    bool complete = status == 0 && read_observations(capture, steps, count + 1);
    fclose(capture);
    if (!complete) {
        printf("{\"event\":\"capture_error\",\"workload\":\"%s\",\"direction\":\"%s\","
               "\"order\":\"%s\",\"exit\":%d}\n", manifest->name, search->direction, order, status);
        return INCONCLUSIVE;
    }

    enum verdict decision = VERIFIED;
    for (unsigned step = 0; step <= count; ++step) {
        const char *metric = "";
        const char *component = step ? manifest->components[search->order[step - 1]] : "baseline";
        enum verdict result = evaluate_step(manifest, &steps[step], &metric);
        if (step == 0 && result == BLOCKED) {
            result = INCONCLUSIVE;
        }
        if (decision == VERIFIED && result != VERIFIED) {
            decision = result;
            if (result == BLOCKED) {
                memcpy(rejection->order, search->order, count * sizeof(search->order[0]));
                rejection->step = step;
                rejection->requirement = find_metric(manifest->required, manifest->required_count, metric);
                rejection->observed = find_metric(steps[step].metrics, steps[step].count, metric)->value;
            }
        }
        printf("{\"event\":\"step\",\"workload\":\"%s\",\"direction\":\"%s\",\"order\":\"%s\","
               "\"step\":%u,\"component\":\"%s\",\"verdict\":\"%s\",\"first_failed_metric\":\"%s\",\"observed\":",
               manifest->name, search->direction, order, step, component, verdict_name(result), metric);
        print_metrics(steps[step].metrics, steps[step].count);
        puts("}");
    }
    return decision;
}

static bool prune_order(struct search *search, const char *order)
{
    for (unsigned index = 0; index < search->rejection_count; ++index) {
        const struct rejection *failure = &search->rejections[index];
        if (memcmp(search->order, failure->order, failure->step * sizeof(search->order[0])) != 0) {
            continue;
        }
        const struct manifest *manifest = search->manifest;
        char prefix[MAX_COMPONENTS * NAME_SIZE], evidence_order[MAX_COMPONENTS * NAME_SIZE];
        describe_order(manifest, failure->order, failure->step, prefix);
        describe_order(manifest, failure->order, manifest->component_count, evidence_order);
        printf("{\"event\":\"pruned\",\"workload\":\"%s\",\"direction\":\"%s\",\"order\":\"%s\","
               "\"prefix\":\"%s\",\"evidence_order\":\"%s\",\"step\":%u,"
               "\"metric\":\"%s\",\"expected\":%ld,\"observed\":%ld}\n",
               manifest->name, search->direction, order, prefix, evidence_order, failure->step,
               failure->requirement->name, failure->requirement->value, failure->observed);
        ++search->pruned;
        return true;
    }
    return false;
}

static void check_order(struct search *search, bool use_pruning)
{
    char order[MAX_COMPONENTS * NAME_SIZE];
    describe_order(search->manifest, search->order, search->manifest->component_count, order);
    if (use_pruning && prune_order(search, order)) {
        return;
    }
    struct rejection rejection = {0};
    enum verdict verdict = run_trial(search, order, &rejection);
    switch (verdict) {
    case VERIFIED:
        if (search->verified++ == 0) {
            strcpy(search->verified_order, order);
        }
        break;
    case BLOCKED:
        ++search->blocked;
        if (use_pruning && rejection.step < search->manifest->component_count) {
            search->rejections[search->rejection_count++] = rejection;
        }
        break;
    case INCONCLUSIVE:
        ++search->inconclusive;
        break;
    }
    printf("{\"event\":\"trial\",\"workload\":\"%s\",\"direction\":\"%s\",\"order\":\"%s\",\"verdict\":\"%s\"}\n",
           search->manifest->name, search->direction, order, verdict_name(verdict));
}

static void search_orders(struct search *search, unsigned depth, unsigned used)
{
    if (depth == search->manifest->component_count) {
        check_order(search, search->manifest->prune_prefixes);
        return;
    }
    for (unsigned candidate = 0; candidate < search->manifest->component_count; ++candidate) {
        if (!(used & (1U << candidate))) {
            search->order[depth] = candidate;
            search_orders(search, depth + 1, used | (1U << candidate));
        }
    }
}

static enum verdict print_decision(const struct search *search)
{
    enum verdict verdict = search->verified ? VERIFIED : (search->inconclusive ? INCONCLUSIVE : BLOCKED);
    printf("{\"event\":\"decision\",\"workload\":\"%s\",\"direction\":\"%s\",\"verdict\":\"%s\","
           "\"plan\":\"%s\",\"verified\":%u,\"blocked\":%u,\"inconclusive\":%u,\"pruned\":%u}\n",
           search->manifest->name, search->direction, verdict_name(verdict), search->verified_order, search->verified,
           search->blocked, search->inconclusive, search->pruned);
    return verdict;
}

static bool explicit_order(struct search *search, int components, char **names)
{
    if ((unsigned)components != search->manifest->component_count) {
        return false;
    }
    unsigned used = 0;
    for (int position = 0; position < components; ++position) {
        int component = find_component(search->manifest, names[position]);
        if (component < 0 || (used & (1U << component))) {
            return false;
        }
        used |= 1U << component;
        search->order[position] = (unsigned)component;
    }
    return true;
}

int main(int argc, char **argv)
{
    bool search_all = argc == 3 && strcmp(argv[1], "plan") == 0;
    bool verify_order = argc >= 6 && strcmp(argv[1], "verify") == 0 &&
        (strcmp(argv[3], "upgrade") == 0 || strcmp(argv[3], "rollback") == 0);
    if (!search_all && !verify_order) {
        fputs("Usage: rollout-proof plan MANIFEST\n"
              "       rollout-proof verify MANIFEST upgrade|rollback COMPONENT...\n", stderr);
        return EXIT_FAILURE;
    }
    struct manifest manifest = {0};
    if (!read_manifest(&manifest, argv[2])) {
        return EXIT_FAILURE;
    }
    struct search upgrade = {.manifest = &manifest, .direction = "upgrade"};
    struct search rollback = {.manifest = &manifest, .direction = "rollback"};
    struct search *selected = verify_order && strcmp(argv[3], "rollback") == 0 ? &rollback : &upgrade;
    if (verify_order && !explicit_order(selected, argc - 4, argv + 4)) {
        fputs("Use every manifest component exactly once.\n", stderr);
        return EXIT_FAILURE;
    }

    struct utsname target;
    if (uname(&target) != 0) {
        perror("uname");
        return EXIT_FAILURE;
    }
    printf("{\"event\":\"rehearsal\",\"workload\":\"%s\",\"os\":\"%s\",\"release\":\"%s\",\"expected\":",
           manifest.name, target.sysname, target.release);
    print_metrics(manifest.required, manifest.required_count);
    puts("}");
    enum verdict result;
    if (search_all) {
        search_orders(&upgrade, 0, 0);
        search_orders(&rollback, 0, 0);
        enum verdict forward = print_decision(&upgrade);
        enum verdict backward = print_decision(&rollback);
        result = forward > backward ? forward : backward;
    } else {
        check_order(selected, false);
        result = print_decision(selected);
    }
    if (fflush(stdout) == EOF) {
        return EXIT_FAILURE;
    }
    return result == VERIFIED ? EXIT_SUCCESS : result == BLOCKED ? 2 : 3;
}
