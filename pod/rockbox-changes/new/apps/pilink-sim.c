/* This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License, version 2 or later. */
#include "config.h"
#include "system.h"
#include "kernel.h"
#include "thread.h"
#include "button.h"
#include "lcd.h"
#include "usb.h"
#include "pilink-sim.h"
#include <stdlib.h>
extern int sim_pl_open(const char *path);
extern int sim_pl_read(int fd, void *buf, int len);
extern int sim_pl_write(int fd, const void *buf, int len);
extern int sim_pl_dump(const char *path, const void *buf, int len);
static int tty = -1, ctl = -1;
static bool started;
static void (*rx_cb)(const unsigned char *, int);
static long stack[0x4000 / sizeof(long)];
static void ctl_line(char *l)
{
    if (l[0] == 'K')
        button_queue_post(strtol(l + 2, NULL, 16), 1 << 24);
    else if (l[0] == 'D')
        sim_pl_dump(l + 2, FBADDR(0, 0), LCD_WIDTH * LCD_HEIGHT * sizeof(fb_data));
}
static void poll_thread(void)
{
    static unsigned char buf[4096];
    static char line[200];
    unsigned int len = 0;
    while (1)
    {
        int n = sim_pl_read(tty, buf, sizeof(buf));
        if (n > 0 && rx_cb)
            rx_cb(buf, n);
        char c;
        while (sim_pl_read(ctl, &c, 1) == 1)
        {
            if (c == '\n')
            {
                line[len] = 0;
                len = 0;
                ctl_line(line);
            }
            else if (len < sizeof(line) - 1)
                line[len++] = c;
        }
        sleep(1);
    }
}
void usb_serial_set_rx_callback(void (*callback)(const unsigned char *, int))
{
    rx_cb = callback;
    if (started)
        return;
    started = true;
    tty = sim_pl_open(getenv("PILINK_TTY"));
    ctl = sim_pl_open(getenv("PILINK_CTL"));
    create_thread(poll_thread, stack, sizeof(stack), 0, "pilink sim"
                  IF_PRIO(, PRIORITY_USER_INTERFACE) IF_COP(, CPU));
}
void usb_serial_send(const unsigned char *data, int length)
{
    sim_pl_write(tty, data, length);
}
