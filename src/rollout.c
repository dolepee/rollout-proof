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

enum { MAX_COMPONENTS = 8, DEFAULT_BUDGET = 200, MAX_BUDGET = 2000, MAX_METRICS = 32, NAME_SIZE = 40,
       TIMEOUT_SECONDS = 15 };
enum verdict { VERIFIED, BLOCKED, INCONCLUSIVE };
enum direction { UPGRADE, ROLLBACK };
static const char *const direction_names[] = {"upgrade", "rollback"};

struct metric {
    char name[NAME_SIZE];
    long value;
};

struct constraints {
    unsigned predecessors[MAX_COMPONENTS];
    unsigned commutes[MAX_COMPONENTS];
};

struct manifest {
    char name[NAME_SIZE];
    char adapter[PATH_MAX];
    char components[MAX_COMPONENTS][NAME_SIZE];
    struct metric required[MAX_METRICS];
    unsigned component_count;
    unsigned required_count;
    unsigned budget;
    bool prune_prefixes;
    bool constrained;
    struct constraints model[2];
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
    const struct constraints *model;
    const char *direction;
    unsigned order[MAX_COMPONENTS];
    char verified_order[MAX_COMPONENTS * NAME_SIZE];
    unsigned verified;
    unsigned blocked;
    unsigned inconclusive;
    unsigned pruned;
    unsigned representatives;
    unsigned attempts;
    unsigned audits;
    unsigned audit_errors;
    unsigned conflicts;
    unsigned budget_skips;
    struct rejection *rejections;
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

static bool add_constraint(struct manifest *manifest, const char *key, const char *direction,
                           const char *left, const char *right)
{
    int first = find_component(manifest, left);
    int second = find_component(manifest, right);
    if (first < 0 || second < 0 || first == second ||
        (strcmp(direction, "upgrade") != 0 && strcmp(direction, "rollback") != 0)) {
        return false;
    }
    struct constraints *model = &manifest->model[strcmp(direction, "upgrade") == 0 ? UPGRADE : ROLLBACK];
    unsigned a = 1U << first;
    unsigned b = 1U << second;
    if (strcmp(key, "before") == 0) {
        if (model->predecessors[second] & a) {
            return false;
        }
        model->predecessors[second] |= a;
    } else {
        if (model->commutes[first] & b) {
            return false;
        }
        model->commutes[first] |= b;
        model->commutes[second] |= a;
    }
    manifest->constrained = true;
    return true;
}

static bool parse_directive(struct manifest *manifest, const char *path, char *line, bool *adapter_unusable)
{
    const char *space = " \t\r\n";
    char *context;
    const char *key = strtok_r(line, space, &context);
    if (!key || key[0] == '#') {
        return true;
    }
    const char *value = strtok_r(NULL, space, &context);
    const char *detail = strtok_r(NULL, space, &context);
    const char *last = strtok_r(NULL, space, &context);
    if (!value || strtok_r(NULL, space, &context)) {
        return false;
    }
    if (strcmp(key, "before") == 0 || strcmp(key, "commute") == 0) {
        return detail && last && add_constraint(manifest, key, value, detail, last);
    }
    if (last) {
        return false;
    }
    if (strcmp(key, "budget") == 0 && !detail && !manifest->budget) {
        long budget;
        if (!parse_count(value, &budget) || budget < 1 || budget > MAX_BUDGET) {
            return false;
        }
        manifest->budget = (unsigned)budget;
        return true;
    }
    if (strcmp(key, "adapter") == 0) {
        if (detail || manifest->adapter[0]) {
            return false;
        }
        *adapter_unusable = !resolve_adapter(manifest->adapter, path, value);
        return !*adapter_unusable;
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

static bool validate_model(const struct manifest *manifest)
{
    for (unsigned direction = UPGRADE; direction <= ROLLBACK; ++direction) {
        const struct constraints *model = &manifest->model[direction];
        unsigned closure[MAX_COMPONENTS];
        memcpy(closure, model->predecessors, sizeof(closure));
        for (unsigned through = 0; through < manifest->component_count; ++through) {
            for (unsigned node = 0; node < manifest->component_count; ++node) {
                if (closure[node] & (1U << through)) {
                    closure[node] |= closure[through];
                }
            }
        }
        for (unsigned node = 0; node < manifest->component_count; ++node) {
            if (closure[node] & ((1U << node) | model->commutes[node])) {
                return false;
            }
        }
    }
    return !manifest->constrained || !manifest->prune_prefixes;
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
    bool valid = true, adapter_unusable = false;
    while (fgets(line, sizeof(line), file)) {
        ++row;
        if (!strchr(line, '\n') && !feof(file)) {
            valid = false;
            break;
        }
        if (!parse_directive(manifest, path, line, &adapter_unusable)) {
            valid = false;
            break;
        }
    }
    valid = valid && !ferror(file) && manifest->name[0] && manifest->adapter[0] &&
        manifest->component_count >= 2 && manifest->required_count > 0 && validate_model(manifest);
    fclose(file);
    if (adapter_unusable) {
        fprintf(stderr, "Adapter unavailable at manifest line %u: relative paths start in the manifest directory. "
                        "Check that the target exists and is executable.\n", row);
    } else if (!valid) {
        fprintf(stderr, "%s:%u: invalid workload manifest or conflicting constraints\n", filename, row);
    }
    if (!manifest->budget) {
        manifest->budget = DEFAULT_BUDGET;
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

static bool reserve_trial(struct search *search)
{
    if (search->attempts == search->manifest->budget) {
        ++search->budget_skips;
        return false;
    }
    ++search->attempts;
    return true;
}

static void audit_commutation(struct search *search, const char *order, enum verdict original, unsigned left)
{
    if (!reserve_trial(search)) {
        return;
    }
    char alternate[MAX_COMPONENTS * NAME_SIZE];
    describe_order(search->manifest, search->order, search->manifest->component_count, alternate);
    struct rejection rejection = {0};
    enum verdict tested = run_trial(search, alternate, &rejection);
    ++search->audits;
    bool incomplete = tested == INCONCLUSIVE || original == INCONCLUSIVE;
    bool conflict = !incomplete && tested != original;
    search->audit_errors += incomplete;
    search->conflicts += conflict;
    printf("{\"event\":\"commutation_audit\",\"workload\":\"%s\",\"direction\":\"%s\","
           "\"order\":\"%s\",\"alternate\":\"%s\",\"method\":\"%s\",\"left\":%u,\"original\":\"%s\","
           "\"observed\":\"%s\",\"result\":\"%s\"}\n",
           search->manifest->name, search->direction, order, alternate, left ? "adjacent" : "class_reverse",
           left, verdict_name(original), verdict_name(tested),
           incomplete ? "inconclusive" : conflict ? "counterexample" : "agreed");
}

static void reverse_representative(const struct search *search, unsigned alternate[])
{
    unsigned count = search->manifest->component_count;
    unsigned predecessors[MAX_COMPONENTS] = {0};
    for (unsigned index = 0; index < count; ++index) {
        unsigned component = search->order[index];
        for (unsigned earlier = 0; earlier < index; ++earlier) {
            unsigned other = 1U << search->order[earlier];
            if (!(search->model->commutes[component] & other)) {
                predecessors[component] |= other;
            }
        }
    }
    // All noncommuting pairs keep their original order. Take the last order in that class.
    unsigned used = 0;
    for (unsigned position = 0; position < count; ++position) {
        for (unsigned candidate = count; candidate-- > 0;) {
            unsigned move = 1U << candidate;
            if (!(used & move) && !(predecessors[candidate] & ~used)) {
                alternate[position] = candidate;
                used |= move;
                break;
            }
        }
    }
}

static void audit_commutations(struct search *search, const char *order, enum verdict original)
{
    unsigned count = search->manifest->component_count;
    unsigned alternate[MAX_COMPONENTS] = {0};
    reverse_representative(search, alternate);
    bool reverse_tested = memcmp(search->order, alternate, count * sizeof(alternate[0])) == 0;
    for (unsigned left = 0; left + 1 < count; ++left) {
        unsigned first = search->order[left];
        unsigned second = search->order[left + 1];
        if (!(search->model->commutes[first] & (1U << second))) {
            continue;
        }
        search->order[left] = second;
        search->order[left + 1] = first;
        reverse_tested |= memcmp(search->order, alternate, count * sizeof(alternate[0])) == 0;
        audit_commutation(search, order, original, left + 1);
        search->order[left] = first;
        search->order[left + 1] = second;
    }
    if (!reverse_tested) {
        unsigned saved[MAX_COMPONENTS];
        memcpy(saved, search->order, sizeof(saved));
        memcpy(search->order, alternate, sizeof(alternate));
        audit_commutation(search, order, original, 0);
        memcpy(search->order, saved, sizeof(saved));
    }
}

static void check_order(struct search *search, bool use_pruning, bool audit)
{
    char order[MAX_COMPONENTS * NAME_SIZE];
    describe_order(search->manifest, search->order, search->manifest->component_count, order);
    if (use_pruning && prune_order(search, order)) {
        return;
    }
    if (!reserve_trial(search)) {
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
    if (audit) {
        audit_commutations(search, order, verdict);
    }
}

static bool canonical_extension(const struct search *search, unsigned depth, unsigned candidate)
{
    // An independent candidate may move left across any uninterrupted run of commuting moves.
    // Keep the lexicographically first representative of each such equivalence class.
    while (depth) {
        unsigned earlier = search->order[--depth];
        if (!(search->model->commutes[candidate] & (1U << earlier))) {
            break;
        }
        if (earlier > candidate) {
            return false;
        }
    }
    return true;
}

static void search_orders(struct search *search, unsigned depth, unsigned used)
{
    if (depth == search->manifest->component_count) {
        ++search->representatives;
        check_order(search, search->manifest->prune_prefixes, search->manifest->constrained);
        return;
    }
    for (unsigned candidate = 0; candidate < search->manifest->component_count; ++candidate) {
        if (!(used & (1U << candidate)) && !(search->model->predecessors[candidate] & ~used) &&
            canonical_extension(search, depth, candidate)) {
            search->order[depth] = candidate;
            search_orders(search, depth + 1, used | (1U << candidate));
        }
    }
}

static unsigned eligible_orders(const struct search *search)
{
    unsigned counts[1U << MAX_COMPONENTS] = {1};
    unsigned full = (1U << search->manifest->component_count) - 1U;
    for (unsigned used = 0; used < full; ++used) {
        for (unsigned next = 0; next < search->manifest->component_count; ++next) {
            unsigned move = 1U << next;
            if (!(used & move) && !(search->model->predecessors[next] & ~used)) {
                counts[used | move] += counts[used];
            }
        }
    }
    return counts[full];
}

static void print_model(const struct search *search)
{
    unsigned possible = 1;
    for (unsigned a = 0; a < search->manifest->component_count; ++a) {
        possible *= a + 1;
        for (unsigned b = 0; b < search->manifest->component_count; ++b) {
            bool before = (search->model->predecessors[b] & (1U << a)) != 0;
            bool commute = a < b && (search->model->commutes[a] & (1U << b));
            if (before || commute) {
                printf("{\"event\":\"constraint\",\"workload\":\"%s\",\"direction\":\"%s\","
                       "\"kind\":\"%s\",\"first\":\"%s\",\"second\":\"%s\"}\n",
                       search->manifest->name, search->direction, before ? "before" : "commute",
                       search->manifest->components[a], search->manifest->components[b]);
            }
        }
    }
    unsigned eligible = eligible_orders(search);
    printf("{\"event\":\"search_coverage\",\"workload\":\"%s\",\"direction\":\"%s\","
           "\"permutations\":%u,\"eligible\":%u,\"representatives\":%u,\"native_trials\":%u,"
           "\"unexecuted\":%u,\"audits\":%u,\"audit_errors\":%u,\"counterexamples\":%u,"
           "\"budget\":%u,\"budget_skips\":%u}\n",
           search->manifest->name, search->direction, possible, eligible, search->representatives,
           search->attempts, eligible - search->attempts,
           search->audits, search->audit_errors, search->conflicts, search->manifest->budget,
           search->budget_skips);
}

static bool order_is_eligible(const struct search *search)
{
    unsigned used = 0;
    for (unsigned position = 0; position < search->manifest->component_count; ++position) {
        unsigned component = search->order[position];
        if (search->model->predecessors[component] & ~used) {
            return false;
        }
        used |= 1U << component;
    }
    return true;
}

static enum verdict print_decision(const struct search *search, bool policy_denied)
{
    bool modeled = search->manifest->constrained && search->representatives;
    unsigned unexecuted = modeled || search->budget_skips ? eligible_orders(search) - search->attempts : 0;
    bool model_only_block = modeled && unexecuted && !search->verified && !search->inconclusive;
    bool incomplete = search->conflicts || search->budget_skips || search->audit_errors || model_only_block;
    enum verdict verdict = policy_denied ? BLOCKED : incomplete ? INCONCLUSIVE :
        search->verified ? VERIFIED : search->inconclusive ? INCONCLUSIVE : BLOCKED;
    printf("{\"event\":\"decision\",\"workload\":\"%s\",\"direction\":\"%s\",\"verdict\":\"%s\","
           "\"plan\":\"%s\",\"verified\":%u,\"blocked\":%u,\"inconclusive\":%u,\"pruned\":%u",
           search->manifest->name, search->direction, verdict_name(verdict), incomplete ? "" : search->verified_order,
           search->verified,
           search->blocked, search->inconclusive, search->pruned);
    if (modeled || search->budget_skips) {
        const char *coverage = search->budget_skips || search->audit_errors || search->inconclusive
            ? "incomplete" : unexecuted ? "partial" : "complete";
        const char *scope = "none";
        if (verdict == VERIFIED) {
            scope = "tested_order";
        } else if (verdict == BLOCKED) {
            scope = "all_eligible_orders";
        }
        printf(",\"scope\":\"%s\",\"coverage\":\"%s\",\"unexecuted\":%u,\"native_trials\":%u,\"audits\":%u",
               scope, coverage, unexecuted, search->attempts, search->audits);
        if (model_only_block && !search->conflicts && !search->budget_skips && !search->audit_errors) {
            fputs(",\"reason\":\"untested_orders\"", stdout);
        }
        if (incomplete && search->verified) {
            printf(",\"tested_plan\":\"%s\"", search->verified_order);
        }
    } else if (!search->representatives) {
        printf(",\"scope\":\"%s\",\"policy\":\"%s\"", policy_denied ? "requested_order" : "tested_order",
               order_is_eligible(search) ? "eligible" : "excluded");
        if (policy_denied) {
            fputs(",\"reason\":\"policy_excluded\"", stdout);
        }
    }
    puts("}");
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
    bool gate = argc >= 4 && strcmp(argv[1], "gate") == 0;
    bool replay = argc >= 6 && strcmp(argv[1], "verify") == 0;
    bool valid_direction = argc >= 4 && (strcmp(argv[3], "upgrade") == 0 || strcmp(argv[3], "rollback") == 0);
    if (!search_all && (!(gate || replay) || !valid_direction)) {
        fputs("Usage: rollout-proof plan MANIFEST\n"
              "       rollout-proof verify MANIFEST upgrade|rollback COMPONENT...\n"
              "       rollout-proof gate MANIFEST upgrade|rollback [COMPONENT...]\n", stderr);
        return EXIT_FAILURE;
    }
    struct manifest manifest = {0};
    if (!read_manifest(&manifest, argv[2])) {
        return EXIT_FAILURE;
    }
    struct search upgrade = {.manifest = &manifest, .model = &manifest.model[UPGRADE],
                             .direction = direction_names[UPGRADE]};
    struct search rollback = {.manifest = &manifest, .model = &manifest.model[ROLLBACK],
                              .direction = direction_names[ROLLBACK]};
    struct search *selected = !search_all && strcmp(argv[3], "rollback") == 0 ? &rollback : &upgrade;
    bool search_direction = gate && argc == 4;
    bool search_plan = search_all || search_direction;
    if (!search_plan && !explicit_order(selected, argc - 4, argv + 4)) {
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
    if (search_plan) {
        struct rejection *evidence = manifest.prune_prefixes ? calloc(manifest.budget, sizeof(*evidence)) : NULL;
        if (manifest.prune_prefixes && !evidence) {
            perror("allocate prefix evidence");
            return EXIT_FAILURE;
        }
        selected->rejections = evidence;
        search_orders(selected, 0, 0);
        if (search_all) {
            rollback.rejections = evidence;
            search_orders(&rollback, 0, 0);
        }
        free(evidence);
        if (manifest.constrained || selected->budget_skips || (search_all && rollback.budget_skips)) {
            print_model(selected);
            if (search_all) {
                print_model(&rollback);
            }
        }
        result = print_decision(selected, false);
        if (search_all) {
            enum verdict backward = print_decision(&rollback, false);
            if (backward > result) {
                result = backward;
            }
        }
    } else {
        bool policy_denied = gate && !order_is_eligible(selected);
        if (!policy_denied) {
            check_order(selected, false, false);
        }
        result = print_decision(selected, policy_denied);
    }
    if (fflush(stdout) == EOF) {
        return EXIT_FAILURE;
    }
    return result == VERIFIED ? EXIT_SUCCESS : result == BLOCKED ? 2 : 3;
}
