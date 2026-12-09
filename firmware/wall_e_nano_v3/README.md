# tank_fw — прошивка Arduino Nano

Скетч для Arduino IDE. IDE вимагає, щоб папка й головний файл мали однакову назву,
тому скетч лежить тут як `firmware/tank_fw/tank_fw.ino`.

* Плата: **Arduino Nano**, процесор **ATmega328P** (для клонів зі старим бутлоадером — *ATmega328P (Old Bootloader)*).
* Відкрити: *File → Open… → `firmware/tank_fw/tank_fw.ino`*.
* Протокол і підключення: [`docs/protocol.md`](../../docs/protocol.md).

Збірка з командного рядка (так само робить CI):

```bash
arduino-cli core install arduino:avr
arduino-cli compile --fqbn arduino:avr:nano firmware/tank_fw
```
