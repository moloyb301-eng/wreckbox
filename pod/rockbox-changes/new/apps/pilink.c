/***************************************************************************
 * Pi Player link: a screen drawn by a host computer over USB serial, which
 * gets this player's button and wheel events back.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * Draws the WreckBox look: near-black glass, Urbanist and Doto, and the
 * blue, peach and lilac gradient.
 *
 * Lines of UTF-8 text ending in '\n', fields separated by tabs.
 *
 * player -> host
 *   HELLO ver width height artsize thumbsize   screen opened, or answer to Q
 *   G id start count     wants these list items
 *   TH art               wants this small cover
 *   O id index           item chosen            H id index   item held
 *   BACK                 MENU pressed
 *   NP id index          wants now playing
 *   B play|next|prev|select
 *   VOL percent          SEEK ms                ART art  (big cover received)
 *   CV art               wants this cover for the album view
 *   AM art               wants the background that goes with it, 0 for none
 *   BYE id index         screen closed
 *
 * host -> player
 *   L id count selected style title  show a list; style: 1 home, 2 sorted A-Z,
 *                                    4 covers side by side
 *   I id index icon art text subtitle right        one item
 *   R id                             end of a batch of items
 *   X id index                       the item that is playing, -1 none
 *   N state pos dur vol art index total source title artist album format
 *                                    state: 0 none, 1 playing, 2 paused;
 *                                    source: s, y or l
 *   P                                show now playing
 *   M text                           short message
 *   Q                                ask for HELLO again
 *   A art w h, T art w h             big or small cover, then w*h RGB565 pixels
 *   C art w h                        big cover for the album view, likewise
 *   D w h                            background, then w*h RGB888 pixels; it is
 *                                    stretched to the screen; 0 0 for none
 ****************************************************************************/
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "config.h"
#include "system.h"
#include "kernel.h"
#include "action.h"
#include "button.h"
#include "font.h"
#include "lcd.h"
#include "misc.h"
#include "powermgmt.h"
#include "screen_access.h"
#include "settings.h"
#include "usb.h"
#include "viewport.h"
#include "string-extra.h"
#include "pilink.h"
#include "pilink-art.h"
#ifdef SIMULATOR
#include "pilink-sim.h"
#else
#include "usbstack/usb_serial.h"
#endif

#if LCD_WIDTH != 320 || LCD_HEIGHT != 240 || LCD_DEPTH != 16 \
    || (defined(LCD_STRIDEFORMAT) && LCD_STRIDEFORMAT == VERTICAL_STRIDE)
#error Pi Player is drawn for a 320x240 16 bit screen
#endif

#define PILINK_VERSION  4
#define PILINK_RX       MAKE_SYS_EVENT(SYS_EVENT_CLS_MISC, 0x50)
#define RX_SIZE         131072  /* power of 2; holds a few covers */
#define ART_SIZE        120
#define THUMB_SIZE      36
#define THUMBS          96
#define AMB_W           20
#define AMB_H           15
#define TEXT_LEN        96
#define CACHE_ITEMS     256
#define PAGE_ITEMS      32

/* ---- colours ---- */
#define BG      0x08080A
#define TEXT    0xF0F0F0
#define TEXT2   0xADADB0
#define TEXT3   0x7C7C82
#define PEACH   0xEFAF86
#define LILAC   0xBB96DA
#define BLUE    0xA9C8F0
#define WHITE   0xFFFFFF
#define R_(c)   ((int)((c) >> 16) & 255)
#define G_(c)   ((int)((c) >> 8) & 255)
#define B_(c)   ((int)(c) & 255)
#define RGB_(r, g, b) (((unsigned)(r) << 16) | ((unsigned)(g) << 8) | (b))

enum { VIEW_WAIT, VIEW_LIST, VIEW_PLAYING };
static int view;
static bool dirty;                              /* has to be drawn again */
static fb_data *fb;                             /* the screen */
static fb_data bg[LCD_WIDTH * LCD_HEIGHT];      /* what is behind everything */

static unsigned mix(unsigned a, unsigned b, int t)      /* t: 0..255 */
{
    return RGB_(R_(a) + (R_(b) - R_(a)) * t / 255,
                G_(a) + (G_(b) - G_(a)) * t / 255,
                B_(a) + (B_(b) - B_(a)) * t / 255);
}

/* The WreckBox gradient: blue, peach, lilac */
static unsigned smart(int t)
{
    t = MAX(0, MIN(t, 255));
    return t < 128 ? mix(BLUE, PEACH, t * 2) : mix(PEACH, LILAC, (t - 128) * 2);
}

static inline void blend(int x, int y, unsigned c, int a)
{
    fb_data *p = fb + y * LCD_WIDTH + x;
    unsigned v = FB_UNPACK_SCALAR_LCD(*p);
    int r = RGB_UNPACK_RED(v), g = RGB_UNPACK_GREEN(v), b = RGB_UNPACK_BLUE(v);
    r += (R_(c) - r) * a / 255;
    g += (G_(c) - g) * a / 255;
    b += (B_(c) - b) * a / 255;
    *p = FB_RGBPACK(r, g, b);
}

static int root(unsigned n)
{
    unsigned r = 0, bit = 1u << 30;
    while (bit > n)
        bit >>= 2;
    for (; bit; bit >>= 2)
    {
        if (n >= r + bit)
        {
            n -= r + bit;
            r = (r >> 1) + bit;
        }
        else
            r >>= 1;
    }
    return r;
}

/* How much of pixel x,y is inside a w*h box with round corners, 0..255 */
static int inside(int x, int y, int w, int h, int r)
{
    int dx, dy, d;
    if (x < 0 || y < 0 || x >= w || y >= h)
        return 0;
    dx = x < r ? r - x : x >= w - r ? x - (w - r) + 1 : 0;
    dy = y < r ? r - y : y >= h - r ? y - (h - r) + 1 : 0;
    if (!dx || !dy)
        return 255;
    dx = dx * 16 - 8;
    dy = dy * 16 - 8;
    d = r * 16 + 8 - root(dx * dx + dy * dy);
    return d <= 0 ? 0 : d >= 16 ? 255 : d * 255 / 16;
}

enum { FLAT, ACROSS, DIAGONAL };
/* A round box: filled with alpha going from a1 (top) to a2 (bottom), or only
 * its edge */
static void box(int x, int y, int w, int h, int r, int paint, unsigned c,
                int a1, int a2, bool edge)
{
    for (int j = 0; j < h; j++)
    {
        int a = a1 + (a2 - a1) * j / MAX(h - 1, 1);
        for (int i = 0; i < w; i++)
        {
            int in;
            if (edge && i == r && j > 0 && j < h - 1 && w > 2 * r && r > 0
                && j >= r && j < h - r)
                i = w - r;
            in = inside(i, j, w, h, r);
            if (edge)
                in -= inside(i - 1, j - 1, w - 2, h - 2, r - 1);
            if (in > 0)
                blend(x + i, y + j,
                      paint == FLAT ? c : smart(paint == ACROSS ? i * 255 / w
                                           : (i + j) * 255 / (w + h)),
                      in * a / 255);
        }
    }
}

static void glass(int x, int y, int w, int h, int r)
{
    box(x, y, w, h, r, FLAT, WHITE, 16, 10, false);
    box(x, y, w, h, r, FLAT, WHITE, 36, 8, true);
}

static void smart_glass(int x, int y, int w, int h, int r)
{
    box(x, y, w, h, r, DIAGONAL, 0, 60, 34, false);
    box(x, y, w, h, r, DIAGONAL, 0, 170, 110, true);
}

static void restore(int x, int y, int w, int h)
{
    for (int j = y; j < y + h; j++)
        memcpy(fb + j * LCD_WIDTH + x, bg + j * LCD_WIDTH + x,
               w * sizeof(fb_data));
}

/* A picture with round corners */
static void picture(const fb_data *src, int x, int y, int w, int h, int r)
{
    for (int j = 0; j < h; j++)
        for (int i = 0; i < w; i++, src++)
        {
            int in = inside(i, j, w, h, r);
            unsigned v = FB_UNPACK_SCALAR_LCD(*src);
            if (in == 255)
                fb[(y + j) * LCD_WIDTH + x + i] = *src;
            else if (in)
                blend(x + i, y + j, RGB_(RGB_UNPACK_RED(v), RGB_UNPACK_GREEN(v),
                                         RGB_UNPACK_BLUE(v)), in);
        }
}

/* The pixel record; turn (0..179) moves the light on its grooves */
static void record(int x, int y, int size, int turn)
{
    for (int j = 0; j < size; j++)
        for (int i = 0; i < size; i++)
        {
            static const unsigned colour[] =
                { 0, 0x050506, LILAC, PEACH, 0x15151A, 0x202027, 0x34343E };
            int k = j * 32 / size * 32 + i * 32 / size, c = record_class[k];
            if (!c)
                continue;
            unsigned rgb = colour[c];
            if (c == 4 || c == 5)
            {
                int a = (record_angle[k] + 180 - turn + 75) % 90;
                /* two lights, opposite each other, 32 degrees wide */
                if (a >= 0 && a < 16)
                    rgb = c == 4 ? 0x4A4A56 : 0x5C5C6A;
            }
            fb[(y + j) * LCD_WIDTH + x + i] = FB_RGBPACK(R_(rgb), G_(rgb), B_(rgb));
        }
}

static void icon(char id, int x, int y, int scale, unsigned c, int alpha)
{
    for (unsigned n = 0; n < ARRAYLEN(icons); n++)
        if (icons[n].id == id)
            for (int j = 0; j < 12 * scale; j++)
                for (int i = 0; i < 12 * scale; i++)
                    if (icons[n].rows[j / scale] & (0x800 >> (i / scale)))
                        blend(x + i, y + j, c, alpha);
}

/* The background, stretched smoothly from a few colours; dithered, as 16 bit
 * colour shows bands otherwise */
static unsigned char ambient[AMB_W * AMB_H * 3];
static int amb_w, amb_h;

static void make_background(void)
{
    static const unsigned char bayer[16] =
        { 0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5 };
    for (int y = 0; y < LCD_HEIGHT; y++)
    {
        int v = y * (amb_h - 1) * 256 / (LCD_HEIGHT - 1);
        int y0 = MIN(v >> 8, amb_h - 2), fy = v - (y0 << 8);
        const unsigned char *r0 = ambient + y0 * amb_w * 3, *r1 = r0 + amb_w * 3;
        for (int x = 0; x < LCD_WIDTH; x++)
        {
            int u = x * (amb_w - 1) * 256 / (LCD_WIDTH - 1);
            int x0 = MIN(u >> 8, amb_w - 2), fx = u - (x0 << 8), c[3];
            int d = bayer[(y & 3) * 4 + (x & 3)];
            for (int k = 0; k < 3; k++)
            {
                int i = x0 * 3 + k;
                int t = r0[i] * (256 - fx) + r0[i + 3] * fx;
                int b = r1[i] * (256 - fx) + r1[i + 3] * fx;
                c[k] = (t * (256 - fy) + b * fy) >> 16;
                c[k] = MIN(255, c[k] + (k == 1 ? d / 4 : d / 2));
            }
            bg[y * LCD_WIDTH + x] = FB_RGBPACK(c[0], c[1], c[2]);
        }
    }
}

static void default_background(void)
{
    amb_w = AMB_W;
    amb_h = AMB_H;
    for (int y = 0; y < AMB_H; y++)
        for (int x = 0; x < AMB_W; x++)
        {
            int dx = AMB_W - 1 - x, dy = AMB_H - 1 - y;
            int l = MAX(0, 46 - root(dx * dx + y * y) * 3);
            int p = MAX(0, 23 - root(x * x + dy * dy) * 2);
            unsigned c = mix(mix(BG, LILAC, l), PEACH, p);
            unsigned char *o = ambient + (y * AMB_W + x) * 3;
            o[0] = R_(c);
            o[1] = G_(c);
            o[2] = B_(c);
        }
    make_background();
}

/* ---- text ---- */
enum { F_ROW, F_SUB, F_TITLE, F_DOT, F_LCD, FONTS };
static const char * const font_files[FONTS] =
    { "wb-row", "wb-sub", "wb-title", "wb-dot", "wb-lcd" };
static int fonts[FONTS];

static int text_width(int f, const char *s)
{
    int w;
    font_getstringsize((const unsigned char *)s, &w, NULL, fonts[f]);
    return w;
}

static int text_height(int f)
{
    return font_get(fonts[f])->height;
}

/* Text in a box w pixels wide, moved left by skip */
static void text_at(int f, int x, int y, int w, unsigned c, const char *s,
                    int skip)
{
    struct viewport vp, *last;
    if (w <= 0)
        return;
    memset(&vp, 0, sizeof(vp));
    viewport_set_fullscreen(&vp, SCREEN_MAIN);
    vp.buffer = NULL;   /* the screen itself */
    vp.x = x;
    vp.y = y;
    vp.width = MIN(w, LCD_WIDTH - x);
    vp.height = MIN(text_height(f), LCD_HEIGHT - y);
    vp.font = fonts[f];
    vp.drawmode = DRMODE_FG;
    vp.fg_pattern = LCD_RGBPACK(R_(c), G_(c), B_(c));
    last = lcd_set_viewport(&vp);
    lcd_putsxy(-skip, 0, (const unsigned char *)s);
    lcd_set_viewport(last);
}

static void text(int f, int x, int y, int w, unsigned c, const char *s)
{
    text_at(f, x, y, w, c, s, 0);
}

static void text_right(int f, int right, int y, unsigned c, const char *s)
{
    int w = text_width(f, s);
    text(f, right - w, y, w, c, s);
}

static void text_center(int f, int y, unsigned c, const char *s)
{
    int w = MIN(text_width(f, s), LCD_WIDTH);
    text(f, (LCD_WIDTH - w) / 2, y, w, c, s);
}

/* Text that moves when it does not fit. True if it has to be drawn again */
static bool text_moving(int f, int x, int y, int w, unsigned c, const char *s,
                        long since)
{
    int tw = text_width(f, s), gap = 36, skip;
    if (tw <= w)
    {
        text(f, x, y, w, c, s);
        return false;
    }
    skip = MAX(0, (current_tick - since - 2 * HZ) * 32 / HZ) % (tw + gap);
    text_at(f, x, y, w, c, s, skip);
    if (tw + gap - skip < w)
        text(f, x + tw + gap - skip, y, w - (tw + gap - skip), c, s);
    return true;
}

/* A label in capitals */
static void label(int x, int y, int w, unsigned c, const char *s)
{
    char buf[TEXT_LEN];
    int i;
    for (i = 0; s[i] && i < TEXT_LEN - 1; i++)
        buf[i] = s[i] >= 'a' && s[i] <= 'z' ? s[i] - 32 : s[i];
    buf[i] = '\0';
    text(F_DOT, x, y, w, c, buf);
}

static int badge(int x, int y, unsigned c, const char *s)
{
    int w = text_width(F_DOT, s) + 10, h = text_height(F_DOT) + 2;
    box(x, y, w, h, 3, FLAT, c, 140, 140, true);
    text(F_DOT, x + 5, y + 1, w, c, s);
    return w;
}

static void wordmark(int x, int y)
{
    static const char name[] = "WRECKBOX";
    for (int i = 0; i < 8; i++)
    {
        char s[2] = { name[i], 0 };
        text(F_DOT, x, y, 20, smart(i * 255 / 7), s);
        x += text_width(F_DOT, s) + 3;
    }
}

/* ---- receive buffer: filled by the USB thread, emptied by the screen.
 * Threads are cooperative, so neither sees the other half way through ---- */
static unsigned char rx[RX_SIZE];
static unsigned int rx_head, rx_tail;
static bool active, rx_posted;

static void rx_callback(const unsigned char *data, int length)
{
    if (!active)
        return;
    while (length-- > 0 && rx_head - rx_tail < RX_SIZE)
        rx[rx_head++ % RX_SIZE] = *data++;
    if (!rx_posted)
    {
        rx_posted = true;
        button_queue_post(PILINK_RX, 0);
    }
}

static void sendf(const char *fmt, ...) ATTRIBUTE_PRINTF(1, 2);
static void sendf(const char *fmt, ...)
{
    char buf[64];
    va_list ap;
    int len;

    va_start(ap, fmt);
    len = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    usb_serial_send((const unsigned char *)buf, MIN(len, (int)sizeof(buf) - 1));
}

static void send_hello(void)
{
    sendf("HELLO\t%d\t%d\t%d\t%d\t%d\n", PILINK_VERSION, LCD_WIDTH, LCD_HEIGHT,
          ART_SIZE, THUMB_SIZE);
}

/* ---- what is playing ---- */
static struct
{
    int state, pos, dur, vol, art, index, total;
    char source;
    char text[4][TEXT_LEN];         /* title artist album format */
} np;
static long np_tick;                /* when np.pos was right */
static long np_since;               /* when the song came up */
static int seek_pos = -1;
static long vol_tick;               /* last change made here, 0 for none */
static fb_data art[ART_SIZE * ART_SIZE];
static int art_id, art_w, art_h;

static int position(void)
{
    int pos = seek_pos >= 0 ? seek_pos : np.pos;
    if (seek_pos < 0 && np.state == 1)
        pos += (current_tick - np_tick) * (1000 / HZ);
    return MAX(0, np.dur > 0 ? MIN(pos, np.dur) : pos);
}

static int turn(void)
{
    return np.state == 1 ? current_tick * 75 / HZ % 180 : 0;
}

static bool showing_volume(void)
{
    return vol_tick && TIME_BEFORE(current_tick, vol_tick + 3 * HZ / 2);
}

static unsigned source_colour(void)
{
    return np.source == 's' ? BLUE : np.source == 'y' ? PEACH : LILAC;
}

/* ---- small covers ---- */
static struct
{
    int id, w, h;
    long asked;
    int asked_id;
    fb_data pixels[THUMB_SIZE * THUMB_SIZE];
} thumbs[THUMBS];

static void cover(int id, char icon_id, int x, int y)
{
    int n = id % THUMBS;
    if (id > 0 && thumbs[n].id == id)
    {
        picture(thumbs[n].pixels, x + (THUMB_SIZE - thumbs[n].w) / 2,
                y + (THUMB_SIZE - thumbs[n].h) / 2, thumbs[n].w, thumbs[n].h, 7);
        return;
    }
    if (id > 0 && (thumbs[n].asked_id != id
                   || TIME_AFTER(current_tick, thumbs[n].asked + 3 * HZ)))
    {
        thumbs[n].asked_id = id;
        thumbs[n].asked = current_tick;
        sendf("TH\t%d\n", id);
    }
    unsigned c = icon_id == 's' || icon_id == 'A' ? BLUE
               : icon_id == 'y' || icon_id == 'x' ? PEACH : LILAC;
    box(x, y, THUMB_SIZE, THUMB_SIZE, 9, FLAT, c, 48, 24, false);
    box(x, y, THUMB_SIZE, THUMB_SIZE, 9, FLAT, c, 90, 40, true);
    icon(icon_id, x + 6, y + 6, 2, c, 255);
}

/* ---- list ---- */
#define HEAD_H  24
#define ROW_H   42      /* five rows */
#define ROW_MINI_H 44   /* four, above what is playing */
#define CARD_H  53
#define MINI_H  38

static int list_id, list_count, list_style, list_top, list_sel, list_current;
static char list_title[TEXT_LEN];
static struct
{
    int index, art;
    char icon;
    char text[TEXT_LEN], sub[TEXT_LEN], right[10];
} cache[CACHE_ITEMS];
static int asked_page;              /* the page asked for, -1 for none */
static long asked_tick;
static long sel_tick;               /* when the selection moved */
static long fast_tick, last_turn;   /* for the big letter */
static int fast_moves;
static bool moving;                 /* something on screen moves by itself */

static bool show_letter(void)
{
    return (list_style & 2) && fast_tick
           && TIME_BEFORE(current_tick, fast_tick + HZ / 2);
}

static bool is_flow(void)
{
    return list_style & 4;
}

static bool has_mini(void)
{
    return np.state && !(list_style & 5);
}

static int row_height(void)
{
    return list_style & 1 ? CARD_H : has_mini() ? ROW_MINI_H : ROW_H;
}

static int rows_shown(void)
{
    if (is_flow())
        return 9;
    return (LCD_HEIGHT - HEAD_H - (has_mini() ? MINI_H + 2 : 2)) / row_height();
}

static void ask_items(void)
{
    int i, last;
    if (view != VIEW_LIST)
        return;
    if (is_flow())
        list_top = MAX(0, list_sel - 4);
    last = MIN(list_top + rows_shown(), list_count);
    for (i = list_top; i < last; i++)
        if (cache[i % CACHE_ITEMS].index != i)
            break;
    if (i >= last)
        return;
    if (asked_page >= 0 && TIME_BEFORE(current_tick, asked_tick + 2 * HZ))
        return;     /* one request at a time; ask again if it got lost */
    asked_page = i / PAGE_ITEMS;
    asked_tick = current_tick;
    sendf("G\t%d\t%d\t%d\n", list_id, asked_page * PAGE_ITEMS, PAGE_ITEMS);
}

static void draw_row(int item)
{
    int h = row_height(), y = HEAD_H + (item - list_top) * h;
    int n = item % CACHE_ITEMS, x = 12, w, right = LCD_WIDTH - 18, pad;
    bool sel = item == list_sel, cur = item == list_current, card = list_style & 1;
    int f = F_ROW, th = text_height(F_ROW), sh = text_height(F_SUB);

    restore(0, y, LCD_WIDTH, h);
    if (card)
    {
        if (sel)
            smart_glass(6, y + 1, LCD_WIDTH - 18, h - 4, 14);
        else
            glass(6, y + 1, LCD_WIDTH - 18, h - 4, 14);
        x = 14;
        right -= 4;
    }
    else if (sel)
        smart_glass(6, y + 1, LCD_WIDTH - 18, h - 2, 10);
    if (cache[n].index != item)
    {
        text(F_SUB, x + THUMB_SIZE + 10, y + (h - sh) / 2, 100, TEXT3, "...");
        return;
    }

    pad = (h - THUMB_SIZE) / 2;
    if (cache[n].icon == 'r' && !cache[n].art)
        record(x + 2, y + pad + 1, 32, turn());
    else
        cover(cache[n].art, cache[n].icon, x, y + pad - (card ? 1 : 0));
    if (cur)
        box(x - 1, y + pad - 1, THUMB_SIZE + 2, THUMB_SIZE + 2, 8, DIAGONAL, 0,
            255, 255, true);
    x += THUMB_SIZE + 10;
    /* the length of a song only where one looks: names need the room */
    if (cache[n].right[0] && (sel || !strchr(cache[n].right, ':')))
    {
        text_right(F_DOT, right, y + (h - text_height(F_DOT)) / 2,
                   cur ? PEACH : TEXT3, cache[n].right);
        right -= text_width(F_DOT, cache[n].right) + 8;
    }
    w = right - x;
    pad = cache[n].sub[0] ? (h - th - sh) / 2 : (h - th) / 2;
    if (sel)
        moving |= text_moving(f, x, y + pad, w, cur ? PEACH : WHITE,
                              cache[n].text, sel_tick);
    else
        text(f, x, y + pad, w, cur ? PEACH : TEXT, cache[n].text);
    text(F_SUB, x, y + pad + th, w, sel ? TEXT : TEXT2, cache[n].sub);
}

static void draw_mini(void)
{
    int y = LCD_HEIGHT - MINI_H, w = LCD_WIDTH - 12, right = LCD_WIDTH - 18;
    int ty = y + (MINI_H - 4 - text_height(F_ROW)) / 2;
    char buf[16];

    restore(0, y, LCD_WIDTH, MINI_H);
    glass(6, y, w, MINI_H - 4, 11);
    record(10, y + 1, 32, turn());
    if (np.state == 2)
        strcpy(buf, "PAUSED");
    else
    {
        int s = position() / 1000;
        snprintf(buf, sizeof(buf), "%d:%02d", s / 60, s % 60);
    }
    text_right(F_DOT, right, y + (MINI_H - 4 - text_height(F_DOT)) / 2,
               np.state == 2 ? TEXT3 : PEACH, buf);
    text(F_ROW, 50, ty, right - 58 - text_width(F_DOT, buf), TEXT, np.text[0]);
    if (np.dur > 0)
        box(18, y + MINI_H - 6, MAX(2, (position() >> 4) * (w - 24)
            / MAX(np.dur >> 4, 1)), 2, 0, ACROSS, 0, 255, 255, false);
}

static void draw_letter(void)
{
    if (show_letter() && cache[list_sel % CACHE_ITEMS].index == list_sel)
    {
        char s[2] = { cache[list_sel % CACHE_ITEMS].text[0], 0 };
        int w;
        if (s[0] >= 'a' && s[0] <= 'z')
            s[0] -= 32;
        if (s[0] < 'A' || s[0] > 'Z')
            s[0] = '#';
        w = text_width(F_LCD, s);
        box(122, 78, 76, 76, 16, FLAT, 0x1A1426, 240, 240, false);
        box(122, 78, 76, 76, 16, FLAT, LILAC, 130, 60, true);
        text(F_LCD, 160 - w / 2, 116 - text_height(F_LCD) / 2, w, PEACH, s);
    }
}

/* ---- albums, side by side ---- */
#define FLOWS   16
#define FLOW_Y  90      /* the middle of the covers */
#define FLOW_T  170     /* the words below them */
#define FLOW_TH 54
static struct
{
    int id, asked;
    long tick;
    fb_data pixels[ART_SIZE * ART_SIZE];
} flow[FLOWS];
static int flow_pos;            /* the item in the middle, times 256 */
static long flow_tick;          /* when it last moved */
static long flow_rest;          /* when it came to rest */
static int flow_waiting;        /* the cover asked for, 0 for none */
static long flow_asked;
static int flow_ambient;        /* the background is this cover's */
static bool flow_busy;          /* moving: draw again at once */

static void ask_flow(void)
{
    static const signed char order[] = { 0, 1, -1, 2, -2, 3, -3, 4, -4 };
    int n = list_sel % CACHE_ITEMS;
    if (view != VIEW_LIST || !is_flow())
        return;
    if (!flow_busy && cache[n].index == list_sel && cache[n].art != flow_ambient
        && TIME_AFTER(current_tick, flow_rest + HZ / 2))
    {
        flow_ambient = cache[n].art;
        sendf("AM\t%d\n", flow_ambient);
    }
    /* one at a time, the nearest first */
    if (flow_waiting && TIME_BEFORE(current_tick, flow_asked + 3 * HZ / 2))
        return;
    flow_waiting = 0;
    for (unsigned k = 0; k < ARRAYLEN(order); k++)
    {
        int i = list_sel + order[k], id;
        if (i < 0 || i >= list_count || cache[i % CACHE_ITEMS].index != i)
            continue;
        id = cache[i % CACHE_ITEMS].art;
        n = i % FLOWS;
        if (id <= 0 || flow[n].id == id || (flow[n].asked == id
                && TIME_BEFORE(current_tick, flow[n].tick + 8 * HZ)))
            continue;
        flow[n].asked = flow_waiting = id;
        flow[n].tick = flow_asked = current_tick;
        sendf("CV\t%d\n", id);
        return;
    }
}

static inline unsigned shade(unsigned p, int s)         /* s: 0..32 */
{
    return ((((p & 0xF81F) * s) >> 5) & 0xF81F) | ((((p & 0x07E0) * s) >> 5) & 0x07E0);
}

/* A picture seen at an angle: hl and hr are the heights of its sides. It is
 * mirrored in the floor below. The screen is RGB565, as the covers are */
static void leaning(const fb_data *src, int size, int x, int w, int hl, int hr,
                    int light)
{
    for (int i = MAX(0, -x); i < w && x + i < LCD_WIDTH; i++)
    {
        int h = hl + (hr - hl) * i / MAX(w - 1, 1), y = FLOW_Y - h / 2;
        int step = (size << 16) / h, v = step / 2;
        int s = i == 0 || i == w - 1 ? light / 2 : light;       /* softer sides */
        const fb_data *from = src + i * size / w;
        fb_data *to = fb + y * LCD_WIDTH + x + i;
        for (int j = 0; j < h; j++, v += step, to += LCD_WIDTH)
            *to = shade(from[(v >> 16) * size], s);
        to += LCD_WIDTH;
        for (int j = 0; j < 14 && y + h + 1 + j < FLOW_T; j++, to += LCD_WIDTH)
        {
            v -= step;
            *to = shade(from[(v >> 16) * size], (14 - j) * s / 48)
                + shade(*to, 32 - (14 - j) * 32 / 48);
        }
    }
}

static void flow_item(int i)
{
    static fb_data blank[THUMB_SIZE * THUMB_SIZE];
    int d = i * 256 - flow_pos, far = abs(d), a = MIN(far, 256), more = far - a;
    int n = i % FLOWS, c = i % CACHE_ITEMS, id, w, x, in, out, size = ART_SIZE;
    const fb_data *src = NULL;

    if (i < 0 || i >= list_count || far > 1100)
        return;
    id = cache[c].index == i ? cache[c].art : 0;
    if (id > 0 && flow[n].id == id)
        src = flow[n].pixels;
    else if (id > 0 && thumbs[id % THUMBS].id == id
             && thumbs[id % THUMBS].w == THUMB_SIZE)
    {
        src = thumbs[id % THUMBS].pixels;       /* until the big one is here */
        size = THUMB_SIZE;
    }
    if (far == 0 && src && size == ART_SIZE)
    {
        /* at rest: the record looks out from behind it */
        int t = MIN((current_tick - flow_rest) * 256 / (HZ / 4), 256);
        record(160 + 60 - 104 + 34 * (512 - t) * t / 65536, FLOW_Y - 52, 104, 0);
        leaning(src, size, 100, 120, 120, 120, 32);
        box(99, FLOW_Y - 61, 122, 122, 3, DIAGONAL, 0, 255, 255, true);
        flow_busy |= t < 256;
        return;
    }
    if (!src)
    {
        if (!blank[0])
            for (int k = 0; k < THUMB_SIZE * THUMB_SIZE; k++)
            {
                unsigned p = mix(0x3A2E52, 0x14101C, k * 255 / (THUMB_SIZE * THUMB_SIZE));
                blank[k] = FB_RGBPACK(R_(p), G_(p), B_(p));
            }
        src = blank;
        size = THUMB_SIZE;
    }
    w = 120 - 72 * a / 256;
    in = 120 - 38 * a / 256;
    out = 120 - 12 * a / 256;
    x = a * 94 / 256 + more * 38 / 256;
    x = 160 + (d < 0 ? -x : x) - w / 2;
    leaning(src, size, x, w, d < 0 ? out : in, d < 0 ? in : out,
            MAX(8, 32 - 12 * a / 256 - more * 5 / 256));
    if (far == 0)
    {
        if (src == blank)
            record(128, FLOW_Y - 32, 64, 0);
        box(99, FLOW_Y - 61, 122, 122, 3, DIAGONAL, 0, 255, 255, true);
    }
}

static void centered(int f, int y, unsigned c, const char *s)
{
    if (text_width(f, s) <= LCD_WIDTH - 24)
        text_center(f, y, c, s);
    else
        moving |= text_moving(f, 12, y, LCD_WIDTH - 24, c, s, sel_tick);
}

static void draw_flow_text(void)
{
    int n = list_sel % CACHE_ITEMS, w = LCD_WIDTH - 24, bar;
    moving = false;
    restore(0, FLOW_T, LCD_WIDTH, LCD_HEIGHT - FLOW_T);
    if (cache[n].index == list_sel)
    {
        centered(F_TITLE, FLOW_T, TEXT, cache[n].text);
        centered(F_SUB, FLOW_T + text_height(F_TITLE) + 3, TEXT2, cache[n].sub);
    }
    bar = MAX(24, w / MAX(list_count, 1));
    box(12, 230, w, 4, 2, FLAT, WHITE, 24, 24, false);
    box(12 + (list_count > 1 ? (w - bar) * list_sel / (list_count - 1) : 0), 230,
        bar, 4, 2, ACROSS, 0, 255, 255, false);
}

static void draw_flow(void)
{
    char buf[24];
    int target = list_sel * 256, diff, dt = MIN(current_tick - flow_tick, 10);
    int dh = (HEAD_H - text_height(F_DOT)) / 2, mid;

    /* glide there, whatever the time between two pictures; jumps are cut short */
    flow_pos = MAX(target - 900, MIN(flow_pos, target + 900));
    diff = target - flow_pos;
    flow_tick = current_tick;
    if (diff)
    {
        int by = diff * MIN(dt * 22, 256) / 256;
        if (abs(diff) < 10)
            flow_pos = target;
        else
            flow_pos += by ? by : diff > 0 ? 4 : -4;
        flow_rest = current_tick;
    }
    flow_busy = flow_pos != target;

    restore(0, 0, LCD_WIDTH, FLOW_T);
    label(12, dh, 200, TEXT2, list_title);
    snprintf(buf, sizeof(buf), "%d/%d", list_sel + 1, list_count);
    text_right(F_DOT, LCD_WIDTH - 16, dh, TEXT3, buf);
    mid = (flow_pos + 128) >> 8;
    for (int k = 4; k > 0; k--)
    {
        flow_item(mid - k);
        flow_item(mid + k);
    }
    flow_item(mid);
    draw_flow_text();
    draw_letter();
    ask_items();
    ask_flow();
}

static void draw_list(void)
{
    char buf[24];
    int rows = rows_shown(), last, dh = (HEAD_H - text_height(F_DOT)) / 2;

    if (is_flow())
    {
        draw_flow();
        return;
    }
    if (list_sel < list_top)
        list_top = list_sel;
    if (list_sel >= list_top + rows)
        list_top = list_sel - rows + 1;
    list_top = MAX(0, MIN(list_top, list_count - rows));
    last = MIN(list_top + rows, list_count);

    moving = false;
    restore(0, 0, LCD_WIDTH, LCD_HEIGHT);
    if (list_style & 1)
    {
        record(10, 0, 24, turn());
        wordmark(42, dh);
        snprintf(buf, sizeof(buf), "%d%%", battery_level());
    }
    else
    {
        label(12, dh, 200, TEXT2, list_title);
        snprintf(buf, sizeof(buf), "%d/%d", list_count ? list_sel + 1 : 0,
                 list_count);
    }
    text_right(F_DOT, LCD_WIDTH - 16, dh, TEXT3, buf);

    for (int i = list_top; i < last; i++)
        draw_row(i);
    if (!list_count)
    {
        record(144, 76, 32, 0);
        text_center(F_ROW, 120, TEXT2, "Nothing here yet");
    }
    if (list_count > rows)
    {
        int area = rows * row_height() - 4, bar = MAX(18, area * rows / list_count);
        box(LCD_WIDTH - 8, HEAD_H + 2, 4, area, 2, FLAT, WHITE, 20, 20, false);
        box(LCD_WIDTH - 8, HEAD_H + 2 + (area - bar) * list_top
            / (list_count - rows), 4, bar, 2, DIAGONAL, 0, 230, 230, false);
    }
    if (has_mini())
        draw_mini();
    draw_letter();
    ask_items();
}

static void open_list(int id, int count, int selected, int style,
                      const char *title)
{
    if (id != list_id || count != list_count)
        for (int i = 0; i < CACHE_ITEMS; i++)
            cache[i].index = -1;
    if (id != list_id)
    {
        list_top = 0;
        list_current = -1;
    }
    list_id = id;
    list_count = MAX(count, 0);
    list_style = style;
    list_sel = MAX(0, MIN(selected, list_count - 1));
    strmemccpy(list_title, title, sizeof(list_title));
    asked_page = -1;
    sel_tick = flow_rest = flow_tick = current_tick;
    fast_tick = 0;
    flow_pos = list_sel * 256;
    flow_ambient = -1;
    flow_waiting = 0;
    flow_busy = false;
    /* keep what was chosen away from the edge, so it is easy to find */
    if (list_sel < list_top || list_sel >= list_top + rows_shown())
        list_top = MAX(0, list_sel - 2);
}

static void move_list(bool down)
{
#ifdef HAVE_WHEEL_ACCELERATION
    int by = button_apply_acceleration(get_action_data());
#else
    int by = 1;
#endif
    int to = MAX(0, MIN(list_sel + (down ? MAX(by, 1) : -MAX(by, 1)),
                        list_count - 1));
    if (!list_count || to == list_sel)
        return;
    fast_moves = TIME_BEFORE(current_tick, last_turn + HZ / 6) ? fast_moves + 1 : 0;
    last_turn = current_tick;
    if (fast_moves > 12)
        fast_tick = current_tick ? current_tick : 1;
    list_sel = to;
    sel_tick = current_tick;
}

/* ---- now playing ---- */
#define PANEL_X 12
#define PANEL_Y 140
#define PANEL_W 296
#define PANEL_H 66

/* The LCD: deep violet glass with rings and scan lines. Drawn once */
static void panel(void)
{
    static fb_data face[PANEL_W * PANEL_H];
    static bool made;
    if (!made)
    {
        int cx = PANEL_W * 88 / 100, cy = PANEL_H * 110 / 100;
        for (int y = 0; y < PANEL_H; y++)
            for (int x = 0; x < PANEL_W; x++)
            {
                int d = root(((x - cx) * (x - cx) + (y - cy) * (y - cy)) * 256);
                int ring = (d + 56) / 112, off = abs(d - ring * 112);
                unsigned c = mix(0x2A1F3D, 0x07060B, MIN(255, d * 16 / PANEL_W));
                if (ring >= 1 && ring <= 18 && off < 14)
                    c = mix(c, LILAC, MAX(6, 46 - ring * 2) * (14 - off) / 14);
                if (!(y & 1))
                    c = mix(c, 0, 26);
                face[y * PANEL_W + x] = FB_RGBPACK(R_(c), G_(c), B_(c));
            }
        made = true;
    }
    picture(face, PANEL_X, PANEL_Y, PANEL_W, PANEL_H, 12);
    box(PANEL_X, PANEL_Y, PANEL_W, PANEL_H, 12, FLAT, LILAC, 90, 50, true);
}

/* The parts that change while a song plays */
static void draw_progress(void)
{
    int pos = position() / 1000, dur = np.dur / 1000, w = PANEL_W;
    int x = PANEL_X + 12, y = PANEL_Y + 2, lh = text_height(F_LCD), fill;
    char buf[32];

    restore(0, PANEL_Y, LCD_WIDTH, LCD_HEIGHT - PANEL_Y);
    panel();
    if (showing_volume())
    {
        snprintf(buf, sizeof(buf), "%d", np.vol);
        text(F_LCD, x, y, 90, PEACH, buf);
        text(F_DOT, x, y + lh + 1, 100, LILAC, "VOLUME");
        for (int c = 0; c < 20; c++)
            for (int r = 0; r < 5; r++)
            {
                bool on = c * 5 < np.vol;
                box(x + 98 + c * 9, PANEL_Y + 14 + r * 8, 6, 6, 1, FLAT,
                    on ? (c < 10 ? mix(LILAC, BLUE, c * 25)
                                 : mix(BLUE, PEACH, (c - 10) * 25)) : WHITE,
                    on ? 255 : 20, on ? 255 : 20, false);
            }
    }
    else
    {
        int ghost = text_width(F_LCD, "88:88");
        snprintf(buf, sizeof(buf), "%2d:%02d", pos / 60, pos % 60);
        text(F_LCD, x, y, ghost, 0x2E2433, "88:88");
        text_right(F_LCD, x + ghost, y, PEACH, buf);
        snprintf(buf, sizeof(buf), "/ %d:%02d", dur / 60, dur % 60);
        text(F_DOT, x + ghost + 8, y + lh - text_height(F_DOT) - 5, 80, 0x9C7560,
             buf);
        snprintf(buf, sizeof(buf), "%d/%d", np.index + 1, np.total);
        text_right(F_DOT, PANEL_X + w - 12, y + lh + 1, LILAC, buf);
        ghost = text_width(F_DOT, buf);
        text(F_DOT, x, y + lh + 1, w - 36 - ghost, BLUE,
             np.state == 2 ? "PAUSED" : np.text[3]);
        record(PANEL_X + w - 44, PANEL_Y + 6, 32, turn());
    }

    fill = np.dur > 0 ? (position() >> 4) * w / MAX(np.dur >> 4, 1) : 0;
    fill = MIN(fill, w);
    box(PANEL_X, 219, w, 6, 3, FLAT, WHITE, 30, 30, false);
    if (fill > 5)
        box(PANEL_X, 219, fill, 6, 3, ACROSS, 0, 255, 255, false);
    x = MAX(PANEL_X, MIN(PANEL_X + fill - 6, PANEL_X + w - 12));
    box(x - 2, 214, 16, 16, 8, FLAT, PEACH, 70, 70, false);
    box(x, 216, 12, 12, 6, FLAT, WHITE, 255, 255, false);
}

#define NP_ART  12
#define NP_Y    10
#define NP_X    (NP_ART + ART_SIZE + 13)
#define NP_TEXT_H 78
static void draw_titles(void)
{
    int w = LCD_WIDTH - NP_X - 10, y = NP_Y;

    moving = false;
    restore(NP_X, y, LCD_WIDTH - NP_X, NP_TEXT_H);
    moving |= text_moving(F_TITLE, NP_X, y, w, TEXT, np.text[0], np_since);
    y += text_height(F_TITLE) + 2;
    moving |= text_moving(F_ROW, NP_X, y, w, TEXT2, np.text[1], np_since);
    y += text_height(F_ROW) + 1;
    text(F_SUB, NP_X, y, w, TEXT3, np.text[2]);
}

static void draw_playing(void)
{
    int y = NP_Y, by = NP_Y + ART_SIZE - text_height(F_DOT) - 2;
    char buf[16];

    restore(0, 0, LCD_WIDTH, LCD_HEIGHT);
    if (np.art && np.art == art_id)
        picture(art, NP_ART + (ART_SIZE - art_w) / 2, y + (ART_SIZE - art_h) / 2,
                art_w, art_h, 12);
    else
    {
        glass(NP_ART, y, ART_SIZE, ART_SIZE, 12);
        record(NP_ART + (ART_SIZE - 64) / 2, y + (ART_SIZE - 64) / 2, 64, 0);
    }
    box(NP_ART - 1, y - 1, ART_SIZE + 2, ART_SIZE + 2, 13, DIAGONAL, 0, 255, 255, true);
    draw_titles();
    snprintf(buf, sizeof(buf), "%d%%", battery_level());
    text_right(F_DOT, LCD_WIDTH - 12, by + 1, TEXT3, buf);
    badge(NP_X, by, source_colour(),
          np.source == 's' ? "SPOTIFY" : np.source == 'y' ? "YT MUSIC"
                                                          : "LIBRARY");
    draw_progress();
}

/* ---- screen ---- */
static char message[TEXT_LEN];
static long message_tick;

static void draw_waiting(void)
{
    restore(0, 0, LCD_WIDTH, LCD_HEIGHT);
    record(128, 52, 64, current_tick * 75 / HZ % 180);
    wordmark(160 - (text_width(F_DOT, "WRECKBOX") + 21) / 2, 130);
    text_center(F_SUB, 160, TEXT2, usb_inserted() ? "Waiting for the Pi"
                                                  : "Connect the USB cable");
    text_center(F_SUB, 212, TEXT3, "Hold Menu to leave");
}

static void draw(void)
{
    fb = FBADDR(0, 0);
    if (view == VIEW_LIST)
        draw_list();
    else if (view == VIEW_PLAYING)
        draw_playing();
    else
        draw_waiting();
    if (message[0])
    {
        int w = MIN(text_width(F_ROW, message) + 32, LCD_WIDTH - 24);
        int x = (LCD_WIDTH - w) / 2, h = text_height(F_ROW) + 16;
        box(x, 190 - h, w, h, 12, FLAT, 0x1A1426, 245, 245, false);
        box(x, 190 - h, w, h, 12, DIAGONAL, 0, 200, 200, true);
        text(F_ROW, x + 16, 198 - h, w - 32, TEXT, message);
    }
    lcd_update();
}

/* The moving parts, several times a second */
static void draw_moving(void)
{
    if (message[0] && TIME_AFTER(current_tick, message_tick + 3 * HZ / 2))
    {
        message[0] = '\0';
        draw();
        return;
    }
    if (message[0])
        return;
    if (view == VIEW_PLAYING)
    {
        if (moving)
        {
            draw_titles();
            lcd_update_rect(NP_X, NP_Y, LCD_WIDTH - NP_X, NP_TEXT_H);
        }
        draw_progress();
        lcd_update_rect(0, PANEL_Y, LCD_WIDTH, LCD_HEIGHT - PANEL_Y);
    }
    else if (view == VIEW_LIST)
    {
        if (fast_tick && !show_letter())
        {
            fast_tick = 0;
            draw();
            return;
        }
        if (show_letter())
            return;
        if (is_flow())
        {
            if (moving)
            {
                draw_flow_text();
                lcd_update_rect(0, FLOW_T, LCD_WIDTH, LCD_HEIGHT - FLOW_T);
            }
            ask_flow();
            return;
        }
        if (moving)
        {
            draw_row(list_sel);
            lcd_update_rect(0, HEAD_H + (list_sel - list_top) * row_height(),
                            LCD_WIDTH - 10, row_height());
        }
        if (has_mini())
        {
            draw_mini();
            lcd_update_rect(0, LCD_HEIGHT - MINI_H, LCD_WIDTH, MINI_H);
        }
    }
    else
        draw();
}

static void set_view(int new_view)
{
    view = new_view;
    seek_pos = -1;
    if (view == VIEW_PLAYING)
        np_since = current_tick;
}

/* ---- messages from the host ---- */
static char *next_field(char **p)
{
    char *field = *p, *tab = strchr(field, '\t');
    if (tab)
    {
        *tab = '\0';
        *p = tab + 1;
    }
    else
        *p = field + strlen(field);
    return field;
}

static int next_int(char **p)
{
    return atoi(next_field(p));
}

/* Pixels being received: where to, how many bytes, and what they are */
static unsigned char *raw_to;
static int raw_left, raw_id, raw_slot;
static char raw_type;

static void raw_start(char type, char *p)
{
    int id = type == 'D' ? 0 : next_int(&p);
    int w = next_int(&p), h = next_int(&p);
    int n = id > 0 ? id % THUMBS : 0;

    raw_left = 0;
    if (type == 'D' && w == 0)
    {
        default_background();
        dirty = true;
    }
    if (w < 2 || h < 2)
        return;
    if (type == 'D' && w <= AMB_W && h <= AMB_H)
    {
        amb_w = w;
        amb_h = h;
        raw_to = ambient;
        raw_left = w * h * 3;
    }
    else if (type == 'A' && w <= ART_SIZE && h <= ART_SIZE)
    {
        art_id = 0;     /* the old one is being overwritten */
        art_w = w;
        art_h = h;
        raw_to = (unsigned char *)art;
        raw_left = w * h * sizeof(fb_data);
    }
    else if (type == 'C' && id > 0 && w == ART_SIZE && h == ART_SIZE)
    {
        for (n = 0; n < FLOWS && (flow[n].asked != id || flow[n].id == id); n++);
        if (n == FLOWS)
            n = FLOWS - 1;   /* late; it has to go somewhere */
        raw_slot = n;
        flow[n].id = 0;
        flow[n].asked = id;
        raw_to = (unsigned char *)flow[n].pixels;
        raw_left = w * h * sizeof(fb_data);
    }
    else if (type == 'T' && w <= THUMB_SIZE && h <= THUMB_SIZE)
    {
        thumbs[n].id = 0;
        thumbs[n].w = w;
        thumbs[n].h = h;
        raw_to = (unsigned char *)thumbs[n].pixels;
        raw_left = w * h * sizeof(fb_data);
    }
    raw_type = type;
    raw_id = id;
}

static void raw_done(void)
{
    if (raw_type == 'D')
        make_background();
    else if (raw_type == 'A')
    {
        art_id = raw_id;
        sendf("ART\t%d\n", art_id);
    }
    else if (raw_type == 'C')
    {
        flow[raw_slot].id = raw_id;
        if (raw_id == flow_waiting)
            flow_waiting = 0;
    }
    else
        thumbs[raw_id % THUMBS].id = raw_id;
    dirty = true;
}

static void handle_line(char *p)
{
    char type = *next_field(&p);
    int a, b, c, d;

    switch (type)
    {
    case 'L':
        a = next_int(&p);
        b = next_int(&p);
        c = next_int(&p);
        d = next_int(&p);
        set_view(VIEW_LIST);
        open_list(a, b, c, d, next_field(&p));
        dirty = true;
        break;
    case 'I':
        a = next_int(&p);
        b = next_int(&p);
        if (a != list_id || b < 0 || b >= list_count)
            break;
        c = b % CACHE_ITEMS;
        cache[c].index = b;
        cache[c].icon = *next_field(&p);
        cache[c].art = next_int(&p);
        strmemccpy(cache[c].text, next_field(&p), TEXT_LEN);
        strmemccpy(cache[c].sub, next_field(&p), TEXT_LEN);
        strmemccpy(cache[c].right, next_field(&p), sizeof(cache[c].right));
        break;
    case 'R':
        if (next_int(&p) != list_id)
            break;
        asked_page = -1;
        dirty = true;
        break;
    case 'X':
        if (next_int(&p) != list_id)
            break;
        list_current = next_int(&p);
        dirty = true;
        break;
    case 'N':
        np.state = next_int(&p);
        np.pos = next_int(&p);
        np.dur = next_int(&p);
        c = next_int(&p);
        if (!vol_tick || TIME_AFTER(current_tick, vol_tick + HZ))
            np.vol = MAX(0, MIN(c, 100));
        np_tick = current_tick;
        np.art = next_int(&p);
        np.index = next_int(&p);
        np.total = next_int(&p);
        np.source = *next_field(&p);
        for (a = 0; a < 4; a++)
        {
            char *s = next_field(&p);
            if (a < 2 && strncmp(np.text[a], s, TEXT_LEN - 1))
            {
                np_since = current_tick;
                seek_pos = -1;
            }
            strmemccpy(np.text[a], s, TEXT_LEN);
        }
        dirty = true;
        break;
    case 'P':
        if (view != VIEW_PLAYING)
            set_view(VIEW_PLAYING);
        dirty = true;
        break;
    case 'A':
    case 'C':
    case 'T':
    case 'D':
        raw_start(type, p);
        break;
    case 'M':
        strmemccpy(message, p, sizeof(message));
        message_tick = current_tick;
        dirty = true;
        break;
    case 'Q':
        send_hello();
        break;
    }
}

static char line[640];
static unsigned int line_len;
static long rx_tick;

static void handle_rx(void)
{
    rx_posted = false;
    /* the host went away halfway through something: start afresh */
    if (TIME_AFTER(current_tick, rx_tick + HZ))
        raw_left = line_len = 0;
    rx_tick = current_tick;
    while (rx_tail != rx_head)
    {
        unsigned char c = rx[rx_tail++ % RX_SIZE];
        if (raw_left)
        {
            *raw_to++ = c;
            if (--raw_left == 0)
                raw_done();
        }
        else if (c == '\n')
        {
            line[line_len] = '\0';
            line_len = 0;
            handle_line(line);
        }
        else if (line_len < sizeof(line) - 1)
            line[line_len++] = c;
    }
}

/* ---- buttons ---- */
#if CONFIG_KEYPAD != IPOD_4G_PAD
#error Pi Player has no button map for this player
#endif
#define COMMON_KEYS \
    { ACTION_STD_MENU,        BUTTON_MENU|BUTTON_REL,          BUTTON_MENU },   \
    { ACTION_STD_QUICKSCREEN, BUTTON_MENU|BUTTON_REPEAT,       BUTTON_MENU },   \
    { ACTION_STD_OK,          BUTTON_SELECT|BUTTON_REL,        BUTTON_SELECT }, \
    { ACTION_STD_CONTEXT,     BUTTON_SELECT|BUTTON_REPEAT,     BUTTON_SELECT }, \
    { ACTION_WPS_PLAY,        BUTTON_PLAY|BUTTON_REL,          BUTTON_PLAY },   \
    { ACTION_TREE_WPS,        BUTTON_PLAY|BUTTON_REPEAT,       BUTTON_PLAY },   \
    { ACTION_WPS_SKIPPREV,    BUTTON_LEFT|BUTTON_REL,          BUTTON_LEFT },   \
    { ACTION_WPS_SKIPNEXT,    BUTTON_RIGHT|BUTTON_REL,         BUTTON_RIGHT }

static const struct button_mapping list_keys[] = {
    { ACTION_STD_PREV,        BUTTON_SCROLL_BACK,               BUTTON_NONE },
    { ACTION_STD_PREVREPEAT,  BUTTON_SCROLL_BACK|BUTTON_REPEAT, BUTTON_NONE },
    { ACTION_STD_NEXT,        BUTTON_SCROLL_FWD,                BUTTON_NONE },
    { ACTION_STD_NEXTREPEAT,  BUTTON_SCROLL_FWD|BUTTON_REPEAT,  BUTTON_NONE },
    COMMON_KEYS,
    LAST_ITEM_IN_LIST
};

static const struct button_mapping playing_keys[] = {
    { ACTION_WPS_VOLDOWN,     BUTTON_SCROLL_BACK,               BUTTON_NONE },
    { ACTION_WPS_VOLDOWN,     BUTTON_SCROLL_BACK|BUTTON_REPEAT, BUTTON_NONE },
    { ACTION_WPS_VOLUP,       BUTTON_SCROLL_FWD,                BUTTON_NONE },
    { ACTION_WPS_VOLUP,       BUTTON_SCROLL_FWD|BUTTON_REPEAT,  BUTTON_NONE },
    { ACTION_WPS_SEEKBACK,    BUTTON_LEFT|BUTTON_REPEAT,        BUTTON_NONE },
    { ACTION_WPS_SEEKFWD,     BUTTON_RIGHT|BUTTON_REPEAT,       BUTTON_NONE },
    { ACTION_WPS_STOPSEEK,    BUTTON_LEFT|BUTTON_REL,   BUTTON_LEFT|BUTTON_REPEAT },
    { ACTION_WPS_STOPSEEK,    BUTTON_RIGHT|BUTTON_REL,  BUTTON_RIGHT|BUTTON_REPEAT },
    COMMON_KEYS,
    LAST_ITEM_IN_LIST
};

static const struct button_mapping *get_keys(int context)
{
    return (context & ~CONTEXT_PLUGIN) == VIEW_PLAYING ? playing_keys
                                                       : list_keys;
}

static void change_volume(int by)
{
    int vol = MAX(0, MIN(np.vol + by, 100));
    if (vol != np.vol)
        sendf("VOL\t%d\n", vol);
    np.vol = vol;
    vol_tick = current_tick ? current_tick : 1;
}

static int wait_time(void)
{
    if (view == VIEW_LIST && is_flow() && (flow_waiting || flow_ambient
            != cache[list_sel % CACHE_ITEMS].art))
        return HZ / 15;
    if (view == VIEW_WAIT || moving || message[0] || fast_tick)
        return HZ / 15;
    if (np.state == 1 && (view == VIEW_PLAYING || has_mini()))
        return HZ / 10;
    return showing_volume() ? HZ / 4 : HZ;
}

int pilink_screen(void)
{
    bool done = false, was_inserted = usb_inserted();
    long drawn = current_tick, moved = current_tick;

    list_id = list_current = -1;
    list_count = list_style = list_top = list_sel = 0;
    asked_page = seek_pos = -1;
    memset(&np, 0, sizeof(np));
    for (int i = 0; i < THUMBS; i++)
        thumbs[i].id = thumbs[i].asked_id = 0;
    for (int i = 0; i < FLOWS; i++)
        flow[i].id = flow[i].asked = 0;
    vol_tick = fast_tick = 0;
    art_id = raw_left = 0;
    line_len = 0;
    rx_head = rx_tail = 0;
    rx_posted = moving = false;
    message[0] = '\0';
    view = VIEW_WAIT;

    for (int i = 0; i < FONTS; i++)
    {
        char path[MAX_PATH];
        snprintf(path, sizeof(path), FONT_DIR "/%s.fnt", font_files[i]);
        fonts[i] = font_load(path);
        if (fonts[i] < 0)
            fonts[i] = FONT_UI;
    }

    push_current_activity(ACTIVITY_UNKNOWN);
    viewportmanager_theme_enable(SCREEN_MAIN, false, NULL);
    lcd_set_viewport(NULL);
    lcd_scroll_stop();
    default_background();
    usb_serial_set_rx_callback(rx_callback);
    active = true;
    draw();
    send_hello();

    while (!done)
    {
        int action = get_custom_action(CONTEXT_PLUGIN | view,
                                       dirty ? HZ / 50 : wait_time(), get_keys);

        if (usb_inserted() != was_inserted)
        {
            was_inserted = !was_inserted;
            raw_left = line_len = 0;
            np.state = 0;
            set_view(VIEW_WAIT);
            dirty = true;
        }

        switch (action)
        {
        case PILINK_RX:
            handle_rx();
            break;
        case ACTION_NONE:
            ask_items();
            break;
        case ACTION_STD_QUICKSCREEN:
            done = true;
            break;
        case ACTION_STD_MENU:
            sendf("BACK\n");
            break;
        case ACTION_STD_OK:
        case ACTION_STD_CONTEXT:
            if (view == VIEW_PLAYING && action == ACTION_STD_OK)
                sendf("B\tselect\n");
            else if (view == VIEW_LIST && list_count)
                sendf("%c\t%d\t%d\n", action == ACTION_STD_OK ? 'O' : 'H',
                      list_id, list_sel);
            break;
        case ACTION_TREE_WPS:
            sendf("NP\t%d\t%d\n", list_id, list_sel);
            break;
        case ACTION_WPS_PLAY:
            sendf("B\tplay\n");
            break;
        case ACTION_WPS_SKIPNEXT:
            sendf("B\tnext\n");
            break;
        case ACTION_WPS_SKIPPREV:
            sendf("B\tprev\n");
            break;
        case ACTION_STD_NEXT:
        case ACTION_STD_NEXTREPEAT:
        case ACTION_STD_PREV:
        case ACTION_STD_PREVREPEAT:
            if (view == VIEW_LIST)
            {
                move_list(action == ACTION_STD_NEXT
                          || action == ACTION_STD_NEXTREPEAT);
                dirty = true;
            }
            break;
        case ACTION_WPS_VOLUP:
        case ACTION_WPS_VOLDOWN:
            change_volume(action == ACTION_WPS_VOLUP ? 1 : -1);
            moved = current_tick - HZ;
            break;
        case ACTION_WPS_SEEKFWD:
        case ACTION_WPS_SEEKBACK:
            if (np.dur > 0)
            {
                int step = MAX(np.dur / 100, 1000);
                int pos = position();
                seek_pos = action == ACTION_WPS_SEEKFWD
                         ? MIN(pos + step, np.dur) : MAX(pos - step, 0);
                moved = current_tick - HZ;
            }
            break;
        case ACTION_WPS_STOPSEEK:
            if (seek_pos >= 0)
            {
                sendf("SEEK\t%d\n", seek_pos);
                np.pos = seek_pos;
                np_tick = current_tick;
                seek_pos = -1;
            }
            break;
        default:
            if (IS_SYSEVENT(action))
            {
                if (default_event_handler(action) == SYS_USB_CONNECTED)
                    done = true;
                dirty = true;
            }
            break;
        }

        /* Draw when there is nothing left to handle, but do not let a fast
         * wheel or a lot of data hold it up for long */
        if (dirty && (button_queue_count() == 0
                      || TIME_AFTER(current_tick, drawn + HZ / 12)))
        {
            dirty = false;
            draw();
            drawn = moved = current_tick;
            if (view == VIEW_LIST && is_flow() && flow_busy)
                dirty = true;
        }
        else if (!dirty && TIME_AFTER(current_tick, moved + HZ / 18)
                 && wait_time() < HZ)
        {
            draw_moving();
            moved = current_tick;
        }
    }

    active = false;
    usb_serial_set_rx_callback(NULL);
    sendf("BYE\t%d\t%d\n", list_id, list_sel);
    /* the queue is not cleared: a USB event in it would be lost */
    action_wait_for_release();
    viewportmanager_theme_undo(SCREEN_MAIN, true);
    pop_current_activity();
    for (int i = 0; i < FONTS; i++)
        if (fonts[i] != FONT_UI)
            font_unload(fonts[i]);
    return 0;
}
