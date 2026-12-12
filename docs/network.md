# Керування через Wi-Fi

```
Mac (wall-e-gui) ──Wi-Fi, TCP 5555──▶ Pi (robot-tank-bridge) ──UART /dev/ttyTank──▶ Blue Pill
```

Міст передає байти без змін, тому по мережі йде той самий текстовий протокол, що й по UART
([`protocol.md`](protocol.md)). Прошивку міняти не треба.

## Pi

Ansible-роль `robot_pi` (типово `robot_bridge_enabled: true`):

* ставить systemd-сервіс `wall-e-bridge` (`robot-tank-bridge` з venv, від імені `robot_user`, перезапуск при падінні);
* ставить `avahi-daemon` і оголошує сервіс `_wall-e._tcp` (ім'я `wall-e (<hostname>)`), заодно Pi доступна як `<hostname>.local`;
* перезапускає міст, коли оновився код.

| Змінна | Типово | Що робить |
|---|---|---|
| `robot_bridge_enabled` | `true` | `false` — зупинити, вимкнути й прибрати сервіс |
| `robot_bridge_host` | `0.0.0.0` | адреса, на якій слухати |
| `robot_bridge_port` | `5555` | TCP-порт |
| `robot_bridge_mdns` | `true` | оголошення через avahi |
| `robot_bridge_mdns_name` | `wall-e (%h)` | ім'я в списку GUI, `%h` — hostname |

Вручну, без Ansible: `robot-tank-bridge --serial /dev/ttyTank --port 5555 -v`.

Перевірка:

```bash
systemctl status wall-e-bridge
journalctl -u wall-e-bridge -f        # хто підключився, причина відключення
avahi-browse -rt _wall-e._tcp         # пакет avahi-utils
```

## Mac

* GUI: пункт «Wi-Fi: …» у списку портів (знаходиться через mDNS, потрібен пакет `zeroconf` — він в extra `gui`),
  або вписати `wall-e.local`, `wall-e.local:5555`, `192.168.1.50`, `tcp://host:port`. Без порту — 5555.
  Поле «Швидкість» для мережі не має значення: швидкість UART задає міст на Pi.
* CLI: `robot-tank --port wall-e.local status` (так само працює на самій Pi: `--port localhost:5555`).

## Правила мосту і безпека руху

* Один клієнт одночасно. Нове підключення **перехоплює** танк у старого: після обриву Wi-Fi старе
  TCP-з'єднання може ще хвилинами висіти напіввідкритим, а перепідключитися треба одразу.
* Коли клієнт відключився (закрив GUI, натиснув «Відключити», TCP-обрив), міст надсилає `S` — плавну зупинку.
  Тому `robot-tank --port … move 300 300` без `--hold` через міст рушить лише на мить.
* Якщо зв'язок пропав «тихо» (Mac вийшов з зони Wi-Fi), міст про це довідається не одразу
  (TCP keepalive ≈ 15 с). Зупиняє танк **failsafe прошивки**: GUI шле keepalive кожні 150 мс,
  без них через `T` мс (типово 500) мотори плавно стають. Не вимикай failsafe (`T 0`), коли керуєш через Wi-Fi.
* Серійний порт міст відкриває лише на час сесії: коли ніхто не підключений, `robot-tank` на Pi працює з `/dev/ttyTank` напряму.
* Автентифікації немає: будь-хто в цій мережі, хто дістане порт 5555, може керувати танком.
  У чужій мережі обмеж `robot_bridge_host` конкретною адресою або закрий порт фаєрволом.
