/* Simulator stand-in for USB serial: PILINK_TTY is the link, PILINK_CTL takes
 * "K <button hex>" and "D <file>" (dump the screen, raw RGB565) */
#ifndef PILINK_SIM_H
#define PILINK_SIM_H
void usb_serial_send(const unsigned char *data, int length);
void usb_serial_set_rx_callback(void (*callback)(const unsigned char *data,
                                                 int length));
#include "usb.h"
#undef usb_inserted
#define usb_inserted() true
#endif
