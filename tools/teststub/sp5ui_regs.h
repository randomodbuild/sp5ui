// Fake STM32 registers for compiling src/sp5ui.c on the host (SP5UI_TEST).
// The test defines spi2_xfer() itself.
#include <stdint.h>
typedef struct { volatile uint32_t CRL, CRH, IDR, ODR, BSRR, BRR, LCKR; } sp5_gpio_t;
static sp5_gpio_t fake_gpio[5];
#define SP5_GPIOA (&fake_gpio[0])
#define SP5_GPIOB (&fake_gpio[1])
#define SP5_GPIOD (&fake_gpio[3])
#define SP5_GPIOE (&fake_gpio[4])
static volatile uint32_t fake_cr1, fake_sr, fake_dr, fake_mapr2, fake_bcr1,
    fake_btr1, fake_bwtr1;
#define SPI2_CR1 fake_cr1
#define SPI2_SR fake_sr
#define SPI2_DR fake_dr
#define AFIO_MAPR2 fake_mapr2
#define FSMC_BCR1 fake_bcr1
#define FSMC_BTR1 fake_btr1
#define FSMC_BWTR1 fake_bwtr1
