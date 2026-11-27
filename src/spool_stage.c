#include "spool_format.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int encode(FILE *input, FILE *output, int magic)
{
    if (fputc(magic, output) == EOF || fputc(STAGE_VERSION, output) == EOF) {
        return EXIT_FAILURE;
    }
    int byte;
    while ((byte = fgetc(input)) != EOF) {
        if (fputc(STAGE_VERSION == 2 ? byte ^ magic : byte, output) == EOF) {
            return EXIT_FAILURE;
        }
    }
    return ferror(input) ? EXIT_FAILURE : EXIT_SUCCESS;
}

static int decode(FILE *input, FILE *output, int magic)
{
    if (fgetc(input) != magic) {
        return EXIT_FAILURE;
    }
    int version = fgetc(input);
    if (version == 2 && STAGE_VERSION == 1) {
        return READER_UNSUPPORTED_FORMAT;
    }
    if (version != 1 && version != 2) {
        return EXIT_FAILURE;
    }
    int byte;
    while ((byte = fgetc(input)) != EOF) {
        if (fputc(version == 2 ? byte ^ magic : byte, output) == EOF) {
            return EXIT_FAILURE;
        }
    }
    return ferror(input) ? EXIT_FAILURE : EXIT_SUCCESS;
}

static int audit(const char *source, const char *restored, const char *imported)
{
    FILE *original = fopen(source, "rb");
    FILE *archive = fopen(restored, "rb");
    FILE *transfer = fopen(imported, "rb");
    bool valid = original && archive && transfer;
    int byte;
    // The old auditor checks the restored archive. The new one also checks the import.
    while (valid && (byte = fgetc(original)) != EOF) {
        valid = byte == fgetc(archive) && (STAGE_VERSION == 1 || byte == fgetc(transfer));
    }
    valid = valid && fgetc(archive) == EOF && !ferror(original) && !ferror(archive) &&
        (STAGE_VERSION == 1 || (fgetc(transfer) == EOF && !ferror(transfer)));
    if (original) fclose(original);
    if (archive) fclose(archive);
    if (transfer) fclose(transfer);
    return valid ? EXIT_SUCCESS : EXIT_FAILURE;
}

int main(int argc, char **argv)
{
    if (argc == 5 && strcmp(argv[1], "audit") == 0) {
        return audit(argv[2], argv[3], argv[4]);
    }
    if (argc != 4) {
        return EXIT_FAILURE;
    }
    bool archive = strcmp(argv[1], "archive") == 0;
    bool restore = strcmp(argv[1], "restore") == 0;
    bool export = strcmp(argv[1], "export") == 0;
    bool import = strcmp(argv[1], "ingest") == 0;
    if (!archive && !restore && !export && !import) {
        return EXIT_FAILURE;
    }
    FILE *input = fopen(argv[2], "rb");
    FILE *output = fopen(argv[3], "wb");
    int status = EXIT_FAILURE;
    if (input && output) {
        int magic = archive || restore ? 'A' : 'E';
        status = archive || export ? encode(input, output, magic) : decode(input, output, magic);
    }
    if (input) fclose(input);
    if (output && fclose(output) != 0) {
        status = EXIT_FAILURE;
    }
    return status;
}
