/*
 * SkyLang H-ret2 sealed runner — tiny auditable kernel.
 *
 * execve a prebuilt sealed ELF, decode LE i64 SYS_PRINT words to decimal
 * stdout. Does not invoke Python / Lark / Z3 / LXBVM.
 *
 * Rebuild:
 *   cc -O1 -Wall -Wextra -o kernel/hret2_run kernel/hret2_run.c
 *
 * Honesty: the ELF itself is AOT-built by the Python host
 * (tooling/build_hret2_sealed_elf.py). This kernel is the collaborator
 * *run* path. Not H-ret3 catastrophe of the full stack; not CompCert.
 */

#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

static int write_all(int fd, const void *buf, size_t n) {
    const unsigned char *p = buf;
    while (n) {
        ssize_t w = write(fd, p, n);
        if (w < 0) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        p += (size_t)w;
        n -= (size_t)w;
    }
    return 0;
}

static int print_i64(int64_t v) {
    char tmp[32];
    int n = snprintf(tmp, sizeof tmp, "%lld\n", (long long)v);
    if (n < 0 || n >= (int)sizeof tmp) {
        return -1;
    }
    return write_all(STDOUT_FILENO, tmp, (size_t)n);
}

int main(int argc, char **argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: hret2_run <sealed.elf>\n");
        return 2;
    }
    const char *elf = argv[1];
    if (access(elf, X_OK) != 0) {
        perror(elf);
        return 127;
    }

    int pipefd[2];
    if (pipe(pipefd) != 0) {
        perror("pipe");
        return 1;
    }

    pid_t pid = fork();
    if (pid < 0) {
        perror("fork");
        return 1;
    }
    if (pid == 0) {
        close(pipefd[0]);
        if (dup2(pipefd[1], STDOUT_FILENO) < 0) {
            perror("dup2");
            _exit(1);
        }
        close(pipefd[1]);
        char *args[] = {(char *)elf, NULL};
        execv(elf, args);
        perror("execv");
        _exit(127);
    }

    close(pipefd[1]);

    unsigned char buf[4096];
    size_t have = 0;
    for (;;) {
        ssize_t r = read(pipefd[0], buf + have, sizeof(buf) - have);
        if (r < 0) {
            if (errno == EINTR) {
                continue;
            }
            perror("read");
            close(pipefd[0]);
            return 1;
        }
        if (r == 0) {
            break;
        }
        have += (size_t)r;
        while (have >= 8) {
            int64_t word;
            memcpy(&word, buf, 8);
            if (print_i64(word) != 0) {
                close(pipefd[0]);
                return 1;
            }
            memmove(buf, buf + 8, have - 8);
            have -= 8;
        }
        if (have == sizeof(buf)) {
            fprintf(stderr, "hret2_run: leftover stdout not a multiple of 8\n");
            close(pipefd[0]);
            return 1;
        }
    }
    close(pipefd[0]);

    if (have != 0) {
        fprintf(stderr, "hret2_run: truncated word (%zu leftover bytes)\n", have);
        return 1;
    }

    int status = 0;
    if (waitpid(pid, &status, 0) < 0) {
        perror("waitpid");
        return 1;
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    return 1;
}
