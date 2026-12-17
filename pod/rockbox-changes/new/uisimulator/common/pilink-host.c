/* Host side of apps/pilink-sim.c, kept apart from Rockbox's own file API.
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License, version 2 or later. */
#include <fcntl.h>
#include <unistd.h>
int sim_pl_open(const char *path)
{
    return path ? open(path, O_RDWR | O_NONBLOCK | O_NOCTTY) : -1;
}
int sim_pl_read(int fd, void *buf, int len)
{
    return fd < 0 ? -1 : (int)read(fd, buf, len);
}
int sim_pl_write(int fd, const void *buf, int len)
{
    return fd < 0 ? -1 : (int)write(fd, buf, len);
}
int sim_pl_dump(const char *path, const void *buf, int len)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    int n = sim_pl_write(fd, buf, len);
    close(fd);
    return n;
}
