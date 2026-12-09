# wall_e_nano_v3 — прошивка моторів для Arduino Nano

Скетч `tank_fw.ino` (fw 0.2.0): керування двома BTS7960 по ASCII-протоколу від Raspberry Pi.
Назва прошивки в протоколі лишається `tank_fw` (`VER tank_fw x.y.z`, `EV BOOT tank_fw x.y.z`),
на неї розраховує Pi-клієнт `robot_pi`.

* Плата: **Arduino Nano**, процесор **ATmega328P** (для клонів зі старим бутлоадером — *ATmega328P (Old Bootloader)*).
* PWM: `PWM_PRESCALER 8` → ~3.9 кГц (чутно писк, у межах даташита BTS7960); `1` → ~31.4 кГц.
* Протокол і підключення: [`docs/protocol.md`](../../docs/protocol.md).

## Відкрити / зібрати

Arduino IDE та `arduino-cli` вимагають, щоб папка скетчу й головний `.ino` називались однаково.
Зараз файл `tank_fw.ino` лежить у папці `wall_e_nano_v3/`, тому:

* **Arduino IDE:** *File → Open… → `firmware/wall_e_nano_v3/tank_fw.ino`* — IDE запропонує
  створити папку `tank_fw/` і перенести туди файл. Щоб не змінювати репозиторій, краще
  скопіювати файл у тимчасову папку `tank_fw/`.
* **arduino-cli:** так само через тимчасову копію:

```bash
arduino-cli core install arduino:avr
mkdir -p /tmp/tank_fw && cp firmware/wall_e_nano_v3/tank_fw.ino /tmp/tank_fw/
arduino-cli compile --fqbn arduino:avr:nano /tmp/tank_fw
```

Після перейменування файлу на `wall_e_nano_v3.ino` вистачить
`arduino-cli compile --fqbn arduino:avr:nano firmware/wall_e_nano_v3`.
