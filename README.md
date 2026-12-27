# pizerow · Stacja domowa 4.0

Raspberry Pi Zero W, Raspberry Pi OS Trixie, Python 3.11+, SQLite 3.38+, I²C-1.

Rejestrator `main.py` zapisuje co 10 s w UTC. Interfejs wyświetla czas Warszawy
i odświeża dane co 30 s. Nie wymaga CDN ani Node.js na Raspberry.

## Przepływ danych

Czujniki → `main.py` → SQLite (`temperature.db`) → FastAPI (`api.py`) → przeglądarka (`index.html`)

1. **Odczyt i zapis.** Co 10 s `main.py` odczytuje czujniki przez magistralę I²C
   i zapisuje dostępne pomiary w SQLite ze znacznikiem czasu w UTC.
2. **API.** Na żądanie przeglądarki `api.py` odczytuje dane z SQLite. Dla historii
   grupuje pomiary według zakończonych minut i zwraca w JSON średnią, minimum,
   maksimum i liczbę próbek z każdej minuty. Bieżące odczyty udostępnia osobno.
3. **Wykres.** JavaScript w `index.html` pobiera historię przez HTTP i odświeża
   dane co 30 s, gdy strona jest widoczna. Dla dłuższych zakresów wygładza
   średnie minutowe i rysuje wykres na elemencie `<canvas>` z osią czasu
   w strefie `Europe/Warsaw`.

## Instalacja na Raspberry Pi

Kod działa z checkoutu Git w `/opt/IoT_home_sensors`. Rejestrator i API działają
na istniejącym koncie `admin`. Poniższe polecenia wykonaj z tego konta.
Systemd zapewnia rejestratorowi dostęp do grupy `i2c`. Włącz I²C przed
uruchomieniem usług.

```bash
sudo apt install git python3-smbus python3-fastapi python3-uvicorn
sudo install -d -o "$(id -un)" -g "$(id -gn)" -m 0755 /opt/IoT_home_sensors
git clone <URL_REPOZYTORIUM> /opt/IoT_home_sensors
cd /opt/IoT_home_sensors
sudo install -d -o admin -g "$(id -gn admin)" -m 0750 /var/lib/iot-sensors
```

W poleceniu `git clone` zastąp `<URL_REPOZYTORIUM>` adresem swojego repozytorium.
Domyślna baza to `/var/lib/iot-sensors/temperature.db`. Przy nowej instalacji
utwórz ją poleceniem `/usr/bin/python3 schema.py`. Obie jednostki mają
`StateDirectory=iot-sensors`, więc systemd zarządza katalogiem danych
podczas uruchamiania usług.

### Przeniesienie istniejącej bazy

Przed włączeniem nowych usług zapisz kopię starych definicji jednostek poza
repozytorium, a następnie zatrzymaj oba stare procesy. Poniższe polecenia
zakładają, że stara baza znajduje się w `/home/admin/temperature`.

```bash
sudo systemctl stop temperature.service temperature-api.service
/usr/bin/python3 schema.py --import-from /home/admin/temperature/temperature.db
/usr/bin/python3 schema.py --existing
```

Import używa mechanizmu backupu SQLite. Zachowuje pomiary, także zatwierdzone
w pliku WAL, i odmawia nadpisania istniejącej bazy docelowej. Stara baza zostaje
na miejscu. Po przełączeniu usług bieżące pomiary trafiają do nowej lokalizacji.

### Usługi systemd

```bash
sudo install -m 0644 temperature.service temperature-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now temperature.service temperature-api.service
systemctl status temperature.service temperature-api.service --no-pager
curl -fsS http://127.0.0.1:8000/station/summary
```

Dashboard otworzysz pod `http://pizerow.local:8000/` lub adresem IP Raspberry
na porcie 8000. API jest przeznaczone do zaufanej sieci lokalnej.

Jeśli jednostki były wcześniej uruchamiane z innego konta, zatrzymaj obie
usługi przed wymianą plików jednostek. Po `daemon-reload` uruchom je ponownie.
Systemd dostosuje własność domyślnego katalogu `/var/lib/iot-sensors` przy
starcie. Przy własnej ścieżce bazy nadaj kontu `admin` dostęp do danych
przed uruchomieniem usług.

### Własna lokalizacja bazy

Aby zmienić ścieżkę, wpisz w `/etc/iot-sensors.env` na przykład
`IOT_DB_PATH=/srv/iot-data/temperature.db`. Zastosują ją obie usługi oraz
backup i migracja wykonywane przez `upgrade.sh`. Wskaż ścieżkę bezwzględną
poza checkoutem i zapewnij użytkownikowi `admin` zapis do katalogu
i pliku bazy. Przy ręcznym uruchamianiu `schema.py` przekaż tę samą
zmienną, np. `IOT_DB_PATH=/srv/iot-data/temperature.db /usr/bin/python3 schema.py --existing`.
Przy pierwszym tworzeniu bazy pomiń `--existing`. Przy imporcie użyj
`--import-from`.

## Aktualizacja w miejscu

Po zainstalowaniu nowych jednostek uruchamiaj aktualizację z konta `admin`,
które jest właścicielem checkoutu i ma dostęp do `sudo`. Checkout powinien być czysty, gałąź powinna
śledzić zdalną gałąź, a obie usługi powinny działać.

```bash
cd /opt/IoT_home_sensors
bash upgrade.sh
```

Skrypt zatrzymuje obie usługi, tworzy sprawdzony backup SQLite w osobnym
katalogu `/var/lib/iot-sensors/backup-*` i wykonuje `git pull --ff-only`.
Następnie uruchamia migrację, restartuje usługi i sprawdza dashboard, API
historii oraz świeży pomiar BH1750. Zmiany w dostarczonych plikach jednostek
instaluj osobno przez `install` i `systemctl daemon-reload`.

Jeśli któryś krok się nie powiedzie, skrypt cofa checkout do commita sprzed
aktualizacji i uruchamia poprzedni kod z bieżącą bazą. Migracja jest wykonywana
w transakcji i tylko uzupełnia schemat. Dzięki temu wcześniejszy kod może
użyć tej samej bazy, a pomiary zapisane po restarcie pozostają dostępne.
Przyszłe migracje używane z tym skryptem muszą zachować tę kompatybilność.
Backup SQLite służy do ręcznego odzyskiwania danych. Automatyczny rollback
dotyczy tylko wersji wdrożonych już w `/opt/IoT_home_sensors`.

```bash
journalctl -u temperature.service -u temperature-api.service -n 40 --no-pager
```

### Opcjonalne trasy z `legacy_v3.py`

Dashboard i trasy opisane poniżej działają z samego repozytorium.
Jeżeli masz lokalny `legacy_v3.py` i korzystasz z jego dodatkowych tras,
zachowaj osobną kopię pliku. API wciąż dołącza jego trasy z pliku obok
`api.py`, o ile ich ścieżki nie kolidują z wbudowanymi trasami. Przed
przeniesieniem lokalnego modułu sprawdź jego odwołania do plików i ustaw
odczyt bazy przez `config.db_path()`. Repozytorium nie zawiera implementacji
tego modułu.

## Opcjonalny wyświetlacz OLED

`temperature-display.service` jest domyślnie wyłączona. Wyświetlacz SSD1306
128×64 pod adresem `0x3C` pobiera pomiary z lokalnego API. Rejestrator i API
działają niezależnie od ekranu.

```bash
sudo apt install python3-luma.oled python3-pil fonts-dejavu-core i2c-tools
```

Na Pi Zero W dodaj poniższą linię w sekcji `[all]` pliku
`/boot/firmware/config.txt`. Tworzy programową magistralę `/dev/i2c-3`
dla OLED. Czujniki nadal korzystają z I²C-1.
[Dokumentacja nakładek Raspberry Pi](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README).

```ini
dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=23,i2c_gpio_scl=24
```

Przy wyłączonym Raspberry podłącz SDA do BCM 23 (pin 16), SCL do BCM 24
(pin 18), GND do masy, a zgodny moduł 3,3 V do zasilania 3,3 V. Po ponownym
uruchomieniu Raspberry sprawdź, czy `sudo i2cdetect -y 3` pokazuje adres `3c`.

Po udanej aktualizacji `upgrade.sh` instaluje plik jednostki i odświeża
konfigurację systemd. To zachowuje dotychczasowe ustawienie włączenia usługi.
Przy pierwszej instalacji możesz wykonać poniższe polecenia z katalogu
`/opt/IoT_home_sensors`. Po aktualizacji wystarczy polecenie `enable --now`.

```bash
sudo install -m 0644 temperature-display.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now temperature-display.service
journalctl -u temperature-display.service -n 40 --no-pager
```

Polecenie `sudo systemctl disable --now temperature-display.service`
zatrzymuje usługę, wygasza ekran i wyłącza start po restarcie Raspberry.
`upgrade.sh` restartuje OLED tylko wtedy, gdy jest włączony w systemd,
po udanym sprawdzeniu głównych usług. Błąd instalacji lub restartu OLED
nie powoduje rollbacku. Jeśli plik jednostki w `/etc/systemd/system` jest
dowiązaniem symbolicznym, skrypt pomija aktualizację OLED, aby zachować
lokalną konfigurację, w tym ewentualną maskę usługi.

## Dane i wykresy

| Kanał | Czujnik | Pomiar | Adres I²C |
| --- | --- | --- | --- |
| 1 | LM75A | Temperatura | `0x48` |
| 2 | AHT20 | Temperatura | `0x38` |
| 3 | AHT20 | Wilgotność względna (RH) | `0x38` |
| 4 | BMP280 | Temperatura | `0x77` |
| 5 | BMP280 | Ciśnienie | `0x77` |
| 6 | BH1750 | Oświetlenie | `0x23` |

| Temat | Szczegóły |
| --- | --- |
| Pomiar oświetlenia | BH1750 pracuje w trybie `0x20`. Po 200 ms odczytuje się wartość surową. Wynik w luksach to `RAW / 1,2`. Brak odczytu światła przy pracy ciągłej nie zatrzymuje innych pomiarów. |
| `GET /station/summary` | Zwraca `rows` w kolejności kanałów, punkt rosy (`dew`) w °C, wilgotność bezwzględną (`absolute`) w g/m³ oraz trend ciśnienia (`slope`) w hPa/h. Punkt rosy obliczany jest wzorem Magnusa dla wody ze stałymi 17,62 i 243,12. Brakujące wyniki mają wartość `null`. |
| Trend ciśnienia | Regresja liniowa średnich minutowych z ostatnich 6 h. Wymaga co najmniej 324 minut z danymi i co najmniej 354 min między pierwszą a ostatnią minutą z danymi. |
| `GET /station/latest` | Zwraca listę sześciu elementów, po jednym na kanał. |
| `GET /station/history` | Obsługuje `channel=2..6`, `hours=1..168` i opcjonalne `since` w minutach Unix. |
| `GET /dashboard-minutes` | Zwraca historię kanału 1. |
| `/docs` | Dokumentacja API. |

Wykresy korzystają z zamkniętych minut. Dla 1/6/12 h pokazują średnie
minutowe, dla 24/48 h centrowane 5 minut, dla 168 h centrowane 30 minut
(29 pełnych wag i dwie połówki). Okno maleje symetrycznie przy lukach
i końcach zakresu. Statystyki uwzględniają liczebność surowych próbek.
Ostatnie punkty mogą zmienić się po nadejściu kolejnych minut.

## Testy poza Raspberry

    python3 -m pip install fastapi httpx
    python3 -m unittest -v
    node test_window.js

Repozytorium powinno zawierać tylko źródła.
