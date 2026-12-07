# robotank

Гусенична платформа: 2× GB37-3540 (12 В), 2× BTS7960, Arduino Nano V3 керує моторами,
Raspberry Pi — «мозок», зв'язок Nano ↔ Pi по USB. Живлення — LiFePO4 4S.

## Структура

| Шлях | Що там |
|---|---|
| `firmware/tank_fw/` | скетч Arduino IDE для Nano (`tank_fw.ino`) |
| `pi/` | Python-пакет `robot_pi`: клієнт протоколу + CLI `robot-tank` |
| `docs/protocol.md` | підключення, протокол Nano ↔ Pi, калібрування |
| `ansible/` | підготовка Pi: пакети, udev `/dev/ttyNano`, venv з `robot_pi` |
| `.github/workflows/ci.yml` | збірка прошивки, ruff + pytest, syntax-check Ansible |

## Швидкий старт

**Прошивка** — відкрий `firmware/tank_fw/tank_fw.ino` в Arduino IDE, плата *Arduino Nano*.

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

Після цього Nano доступна як `/dev/ttyNano` (типово CH340 `1a86:7523`; для FTDI зміни
`robot_nano_usb_vendor/product`), а CLI — у `~/.venvs/robotank/bin/robot-tank`.

## Розробка

* Зміни — у гілці, злиття в `main` через PR; CI має бути зеленим.
* `cd pi && ruff check . && ruff format . && pytest`
