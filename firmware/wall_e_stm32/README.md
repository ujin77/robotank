# wall_e_stm32 — Blue Pill (STM32F103C8T6) + OLED

Поки що тут лише тестовий скетч `oled_test.ino`: перевірка плати та дисплея SSD1306 128×64 по I2C.

* Ядро: **STM32duino** (*STM32 MCU based boards*), board manager URL:
  `https://github.com/stm32duino/BoardManagerFiles/raw/main/package_stmicroelectronics_index.json`
* Плата: *Generic STM32F1 series → BluePill F103C8* (або *F103CB* для клонів зі 128 КБ).
* Бібліотека: **U8g2** (Library Manager).
* `Serial` іде в USB тільки якщо в меню вибрано *USB support: CDC (generic 'Serial' supersede U(S)ART)*;
  інакше вивід іде в USART1 (PA9 TX / PA10 RX).

## Підключення (I2C1)

| OLED | Blue Pill |
|---|---|
| VCC | 3.3V |
| GND | GND |
| SCL | PB6 |
| SDA | PB7 |

## Що робить тест

* Світлодіод PC13 коротко блимає раз на секунду (працює й без дисплея).
* На OLED — аптайм `HH:MM:SS`, лічильник секунд і знайдена I2C-адреса (0x3C або 0x3D).
* У `Serial` раз на секунду — аптайм і час відправки кадру в мкс.
* Якщо дисплей не відповів на 0x3C/0x3D — швидке блимання і повідомлення в `Serial`.
  Дисплей шукається лише при старті, тож після виправлення дротів потрібен reset.

## Збірка

Як і для Nano, папка (`wall_e_stm32/`) не збігається з назвою файлу (`oled_test.ino`):
IDE запропонує перенести файл, а для `arduino-cli` потрібна копія в папку `oled_test/`:

```bash
arduino-cli core install STMicroelectronics:stm32 \
  --additional-urls https://github.com/stm32duino/BoardManagerFiles/raw/main/package_stmicroelectronics_index.json
arduino-cli lib install U8g2
mkdir -p /tmp/oled_test && cp firmware/wall_e_stm32/oled_test.ino /tmp/oled_test/
arduino-cli compile --fqbn STMicroelectronics:stm32:GenF1:pnum=BLUEPILL_F103C8 /tmp/oled_test
```
