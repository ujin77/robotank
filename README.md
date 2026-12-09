# robotank

Гусенична платформа: 2× GB37-3540 (12 В), 2× BTS7960, моторами керує Arduino Nano V3
або STM32F103 (Blue Pill), Raspberry Pi — «мозок», зв'язок з Pi по USB. Живлення — LiFePO4 4S.

## Структура

| Шлях | Що там |
|---|---|
| `firmware/wall_e_nano_v3/` | скетч Arduino IDE для Nano |
| `firmware/wall_e_stm32/` | той самий протокол на STM32 (PWM 20 кГц, OLED), див. README там |
| `firmware/oled_test/` | тест плати STM32 + OLED |
| `pi/` | Python-пакет `robot_pi`: клієнт протоколу + CLI `robot-tank` |
| `docs/protocol.md` | підключення, протокол Nano ↔ Pi, калібрування |
| `ansible/` | підготовка Pi: пакети, udev `/dev/ttyTank`, venv з `robot_pi` |
| `.github/workflows/ci.yml` | збірка прошивки, ruff + pytest, syntax-check Ansible |

## Швидкий старт

**Прошивка** — відкрий в Arduino IDE `firmware/wall_e_nano_v3/wall_e_nano_v3.ino` (плата *Arduino Nano*)
або `firmware/wall_e_stm32/wall_e_stm32.ino` (налаштування — у `firmware/wall_e_stm32/README.md`).

**Pi (вручну):**

```bash
cd pi
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
robot-tank --port /dev/ttyUSB0 version
robot-tank status
robot-tank move 300 300 --hold 2
```

**Pi (Ansible):**

```bash
cd ansible
cp inventory.example.ini inventory.ini   # вкажи адресу Pi
ansible-playbook site.yml
```

Після цього контролер доступний як `/dev/ttyTank`, а CLI — у `~/.venvs/robotank/bin/robot-tank`.
Плата задається змінною `robot_mcu`: `nano` (типово, CH340 `1a86:7523`) або `stm32` (USB CDC `0483:5740`);
VID/PID — у `robot_mcu_usb_ids`.

## Розробка

* Зміни — у гілці, злиття в `main` через PR; CI має бути зеленим.
* `cd pi && ruff check . && ruff format . && pytest`
