# IoT Home Sensors · Stacja domowa 4.0

Aplikacja dla Raspberry Pi Zero W z Raspberry Pi OS Trixie (32-bit). Każda stacja
używa tej samej wersji kodu. Jej lokalny plik YAML określa czujniki, źródła
pomiarów, bazę i usługi. Domyślna lokalizacja to /etc/iot-sensors/config.yaml.

## Jak działa aplikacja

Czujniki I²C → rejestrator → SQLite → FastAPI → dashboard i opcjonalny OLED

| Plik lub katalog | Rola |
| --- | --- |
| main.py, sensors/ | Odczyt aktywnych czujników, ponawianie komunikacji i wspólny czas UTC każdego cyklu |
| config.py, configs/ | Walidacja YAML i przykładowe profile |
| schema.py, database.py | Migracja, backup, rejestracja kanałów i transakcje SQLite |
| api.py, calculations.py | API, odczyt danych i obliczenia bez zapisu wartości pochodnych |
| dashboard/, oled_display.py | Dashboard v4.0 z wykresem Canvas oraz OLED w układzie B |
| services/, upgrade.sh, apply-config.sh | Jednostki systemd, aktualizacja kodu i zastosowanie lokalnego YAML |
| tests/, dashboard/tests/ | Testy bez Raspberry Pi |

Brak odpowiedzi pojedynczego czujnika pozostawia lukę w danych. Rejestrator
ponawia jego inicjalizację w kolejnych cyklach i zapisuje dostępne odczyty
w jednej transakcji. Po SIGTERM lub SIGINT zamyka połączenia I²C i bazę.
API działa z jednym workerem. Przeglądarka pobiera historię przyrostowo
i rysuje wykres lokalnie, bez CDN. OLED odczytuje to samo API.

## Instalacja od zera

Zaloguj się jako istniejący użytkownik systemowy admin. Wybierz wspólną,
wdrożoną gałąź Git dla wszystkich stacji.

~~~bash
sudo apt update
sudo apt install git python3-smbus python3-fastapi python3-uvicorn python3-pydantic python3-yaml tzdata i2c-tools
sudo install -d -o admin -g "$(id -gn admin)" -m 0755 /opt/IoT_home_sensors
git clone --branch <WSPOLNA_GALAZ> <URL_REPOZYTORIUM> /opt/IoT_home_sensors
cd /opt/IoT_home_sensors
sudo install -d -o root -g "$(id -gn admin)" -m 0750 /etc/iot-sensors
sudo install -m 0640 -o root -g "$(id -gn admin)" configs/minimal.yaml /etc/iot-sensors/config.yaml
sudoedit /etc/iot-sensors/config.yaml
/usr/bin/python3 config.py --validate
~~~

Podstaw adres repozytorium i nazwę wspólnej gałęzi w poleceniu clone. Przed
uruchomieniem skonfiguruj magistrale I²C i zamontowane czujniki. Dla dysku
z własną ścieżką bazy nadaj użytkownikowi admin prawo zapisu do katalogu i bazy.
Domyślny katalog /var/lib/iot-sensors tworzy systemd. W systemie musi istnieć
grupa i2c, z której korzystają jednostki rejestratora i OLED.

~~~bash
bash apply-config.sh --init
systemctl status temperature.service temperature-api.service --no-pager
curl -fsS http://127.0.0.1:8000/api/v1/health
~~~

Opcja --init pozwala utworzyć pustą bazę podczas pierwszej instalacji.
Przy istniejącej bazie używaj domyślnego trybu apply-config.sh, który wymaga
obecności pliku. Dashboard jest dostępny pod adresem np.
http://pizerow.local:8000/ lub adresem IP Raspberry Pi. API jest przeznaczone
do zaufanej sieci lokalnej. Do dostępu wyłącznie z Raspberry ustaw api.host
na 127.0.0.1.

## Pierwsze wdrożenie na działającej stacji v4

1. Opublikuj gotowy commit ze swojego komputera. Tej samej gałęzi użyj
   na wszystkich stacjach.

   ~~~bash
   git push -u origin refactor/configurable-sensor-station
   ~~~

   Na Raspberry zaloguj się jako admin, sprawdź stan checkoutu i zanotuj
   poprzednią gałąź. Zachowaj lokalny legacy_v3.py, jeśli używasz jego tras.

   ~~~bash
   cd /opt/IoT_home_sensors
   git status --short --branch
   git branch --show-current
   git rev-parse HEAD
   systemctl is-enabled temperature.service temperature-api.service temperature-display.service
   systemctl is-active temperature.service temperature-api.service temperature-display.service
   ~~~

2. Zainstaluj nowe zależności i wykonaj kopię jeszcze starym kodem.
   Jeżeli /etc/iot-sensors.env ustawiało IOT_DB_PATH, wpisz tę samą
   bezwzględną ścieżkę w zmiennej db. Domyślna wartość znajduje się poniżej.

   ~~~bash
   sudo apt install python3-pydantic python3-yaml tzdata
   db=/var/lib/iot-sensors/temperature.db
   snapshot=$(mktemp -d /var/lib/iot-sensors/pre-refactor-XXXXXXXX)
   git rev-parse HEAD > "$snapshot/commit"
   git branch --show-current > "$snapshot/branch"
   IOT_DB_PATH="$db" /usr/bin/python3 schema.py --backup "$snapshot/temperature.db"
   printf '%s\n' "$snapshot"
   ~~~

3. Pobierz wspólną gałąź i przełącz checkout na nią. Gdy gałąź istnieje tylko
   w origin, git switch utworzy lokalną gałąź śledzącą.

   ~~~bash
   git fetch origin
   git switch refactor/configurable-sensor-station
   sudo install -d -o root -g "$(id -gn admin)" -m 0750 /etc/iot-sensors
   ~~~

   Jeżeli nie masz jeszcze lokalnego YAML, wybierz jeden profil. Dla stacji na
   poddaszu użyj configs/attic.yaml. Dla dotychczasowego stanowiska ze wszystkimi
   czujnikami użyj configs/development.yaml i zainstaluj zależności OLED.

   ~~~bash
   if ! sudo test -e /etc/iot-sensors/config.yaml; then
     sudo install -m 0640 -o root -g "$(id -gn admin)" configs/attic.yaml /etc/iot-sensors/config.yaml
   fi
   sudoedit /etc/iot-sensors/config.yaml
   /usr/bin/python3 config.py --validate
   ~~~

   Ustaw storage.database na ścieżkę z kroku 2. Zachowaj device.id: pizerow
   i identyfikatory lm75a, aht20, bmp280, bh1750 dla dotychczasowych instancji.
   Pole name możesz zmienić dowolnie. Sprawdź display.enabled i magistrale.
   Na czas przejścia możesz zostawić stary IOT_DB_PATH w pliku środowiska,
   aby stary kod po ewentualnym rollbacku korzystał z właściwej bazy.

4. Zastosuj konfigurację. Skrypt zapisze drugi backup SQLite, zapisze stan
   trzech jednostek systemd, wykona migrację i wystartuje aktywne komponenty.

   ~~~bash
   bash apply-config.sh
   curl -fsS http://127.0.0.1:8000/api/v1/device
   curl -fsS http://127.0.0.1:8000/api/v1/health
   journalctl -u temperature.service -u temperature-api.service -u temperature-display.service -n 40 --no-pager
   ~~~

   Polecenia curl dotyczą profilu z włączonym API na domyślnym porcie.
   Otwórz dashboard i wybierz zakres, który obejmuje dane sprzed migracji.

5. Gdy pierwsze przełączenie nie powiedzie się, zanotuj ścieżkę kopii jednostek
   wypisaną przez apply-config.sh. Gdy skrypt zakończył się błędem, próbuje je
   przywrócić. Wróć do poprzedniego checkoutu przez git switch "$(cat
   "$snapshot/branch")" i sprawdź commit z pliku "$snapshot/commit". Jeżeli
   jednostki wymagają ręcznego przywrócenia, skorzystaj z procedury rollbacku
   poniżej. Zrestartuj jednostki, które działały przed migracją. Stary kod
   nadal odczytuje pomiary w dotychczasowym formacie.

### Baza ze starszej instalacji poza /var/lib

Jeżeli stara baza znajduje się np. pod /home/admin/temperature/temperature.db,
ustaw w YAML docelową ścieżkę, przygotuj jej katalog i po zatrzymaniu starego
rejestratora wykonaj import. Import kopiuje także zatwierdzone dane z WAL
i odmawia nadpisania pliku docelowego.

~~~bash
sudo install -d -o admin -g "$(id -gn admin)" -m 0750 /var/lib/iot-sensors
sudo systemctl stop temperature.service
/usr/bin/python3 schema.py --import-from /home/admin/temperature/temperature.db
bash apply-config.sh
~~~

## Konfiguracja YAML

Priorytet ścieżek to jawne --config w config.py i schema.py, potem
IOT_CONFIG_PATH, a na końcu /etc/iot-sensors/config.yaml. Procesy wczytują
konfigurację przy starcie. Dla usług systemd i obu skryptów wdrożenia
alternatywną ścieżkę można ustawić w /etc/iot-sensors.env przez
IOT_CONFIG_PATH=/bezwzgledna/sciezka/config.yaml. Przy ręcznym uruchamianiu
Pythona ustaw tę zmienną samodzielnie. Ścieżka do bazy jest w storage.database.

~~~bash
/usr/bin/python3 config.py --validate
/usr/bin/python3 config.py --validate --config configs/attic.yaml
IOT_CONFIG_PATH="$PWD/configs/minimal.yaml" /usr/bin/python3 config.py --enabled-services
~~~

Walidacja sprawdza składnię, zależności i konfigurację adresów bez odczytów
I²C. Adres zapisany jako 0x38 albo 56 jest liczbą, więc wpisz go bez cudzysłowu.
Walidator odrzuca zduplikowane klucze i nieznane pola.

| Pole | Domyślna wartość i zasady |
| --- | --- |
| config_version | Wymagane. Liczba 1. |
| device.id | Wymagany. Stały identyfikator stacji. Małe litery ASCII, cyfry, później także myślnik i podkreślenie. Do 64 znaków. |
| device.name, device.location | Wymagane nazwy widoczne na dashboardzie. Do 128 znaków. |
| device.timezone | Europe/Warsaw. Nazwa strefy IANA używana do wyświetlania czasu. Zapis zawsze w UTC. |
| storage.database | /var/lib/iot-sensors/temperature.db. Bezwzględna ścieżka pliku poza checkoutem. |
| measurement.interval_seconds | 10. Czas od początku jednego cyklu do początku następnego, o ile odczyty mieszczą się w interwale. |
| measurement.stale_after_seconds | 90. Musi być większe od interval_seconds. Oba pola przyjmują całkowite sekundy od 1 do 86400. |
| sensors | Pusta mapa. Jej klucze są identyfikatorami poszczególnych instancji i mają tę samą składnię co device.id. |
| sensors.<id>.enabled | true. Wyłączony czujnik nie otwiera I²C i nie dodaje kanałów. |
| sensors.<id>.type, name | Wymagane. Sterowniki lm75a, aht20, bmp280, bh1750. Nazwa służy do wyświetlania. |
| sensors.<id>.bus, address | Wymagane. Numer magistrali 0–65535 i adres 7-bitowy z zakresu 0x08–0x77. Dwa aktywne elementy, w tym OLED, nie mogą mieć tego samego adresu na tej samej magistrali. |
| sources | Pusta mapa. Wspierane klucze to temperature, humidity, pressure, illuminance. Wartość musi wskazywać aktywną instancję obsługującą daną metrykę. |
| api.enabled, host, port | true, 0.0.0.0, 8000. Host to adres IPv4 lub IPv6, a port należy do zakresu 1–65535. |
| dashboard.enabled, refresh_seconds | true, 30 (1–86400 s). Dashboard wymaga aktywnego API. |
| dashboard.history | Lista z parami hours/window_minutes. Domyślnie 1/1, 6/1, 12/1, 24/5, 48/5, 168/30. Zakres hours to 1–168, a window_minutes to 1–60. Zakresy godzin na liście muszą być unikalne. |
| calculations.dew_point.enabled, calculations.absolute_humidity.enabled | false. Oba wymagają źródeł temperature i humidity. |
| calculations.dew_point_margin.warning_below_c, alarm_below_c, hysteresis_c | 5,0°C, 2,0°C, 0,5°C. Margines jest dostępny przy włączonym punkcie rosy. Próg alarmu jest niższy od progu ostrzeżenia, a histereza jest nieujemna. |
| calculations.pressure_trend.enabled, window_hours | false, 6 (1–168 h). Trend wymaga źródła pressure. |
| display.enabled, driver, bus, address | false, ssd1306, 3, 0x3C. OLED wymaga włączonego API. |
| display.width, height, refresh_seconds | 128, 64, 10 (1–86400 s). Układ B obsługuje ekran 128×64. Wiersze korzystają ze źródeł temperature, humidity i pressure. |
| logging.level | INFO. Dopuszczalne DEBUG, INFO, WARNING, ERROR, CRITICAL. |

Jeżeli nie ustawisz źródła metryki, dashboard wyróżni pierwszą aktywną
instancję z daną metryką. OLED w polu bez źródła pokaże symbol braku wartości.
Przy wyłączonym API ustaw też dashboard.enabled i display.enabled na false.

| Profil | Aktywne czujniki | OLED | Obliczenia |
| --- | --- | --- | --- |
| configs/development.yaml i configs/config.example.yaml | LM75A, AHT20, BMP280, BH1750 | Tak | Punkt rosy, wilgotność bezwzględna, trend ciśnienia |
| configs/attic.yaml | LM75A, AHT20, BMP280 | Tak | Punkt rosy, wilgotność bezwzględna, trend ciśnienia |
| configs/minimal.yaml | AHT20 | Nie | Punkt rosy i wilgotność bezwzględna |

API i dashboard są włączone w każdym przykładowym profilu. Dla nowej stacji
ustaw własny stabilny device.id. Zmiana tego pola powoduje rejestrację
oddzielnych kanałów. Stara historia pozostaje przypisana do starego urządzenia.
Podobnie zmiana klucza instancji tworzy kanały pod nowym identyfikatorem.
Dwie instancje tego samego sterownika wymagają różnych kluczy i różnych par
magistrala–adres.

## Magistrale I²C i ekran

Włącz sprzętowe I²C przez sudo raspi-config, opcję Interface Options → I2C.
Po włączeniu pojawi się /dev/i2c-1. Przykładowe adresy to LM75A 0x48,
AHT20 0x38, BMP280 0x77, BH1750 0x23. Dobierz wartości do swoich modułów.
Sprawdź połączenia przy wyłączonym zasilaniu. [Konfiguracja I²C na Raspberry Pi](https://www.raspberrypi.com/documentation/computers/configuration.html#enable-or-disable-i2c).

Jeżeli używasz OLED, doinstaluj zależności.

~~~bash
sudo apt install python3-luma.oled python3-pil fonts-dejavu-core
~~~

Profile z OLED używają programowej magistrali I²C-3. W sekcji [all] pliku
/boot/firmware/config.txt dodaj:

~~~ini
dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=23,i2c_gpio_scl=24
~~~

Dla tej nakładki SDA podłącz do BCM 23 (pin 16), SCL do BCM 24 (pin 18),
GND do masy, a zgodny moduł 3,3 V do zasilania 3,3 V. Po restarcie sprawdź
ls /dev/i2c-* i adres 0x3c przez sudo i2cdetect -y 3 przy zatrzymanym OLED.
[Dokumentacja nakładek Raspberry Pi](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README).

OLED pokazuje dużą temperaturę, wilgotność z monochromatyczną kroplą i
ciśnienie w hPa. Przy utracie API i po upływie stale_after_seconds pokazuje
braki pomiarów. Zatrzymanie usługi wygasza ekran. Po awarii systemd ponawia
uruchomienie OLED niezależnie od innych komponentów.

## Usługi, aktualizacja i rollback

| Jednostka | Warunek uruchomienia |
| --- | --- |
| temperature.service | Co najmniej jeden aktywny czujnik |
| temperature-api.service | api.enabled |
| temperature-display.service | display.enabled |

Dashboard jest trasą / obsługiwaną przez API, gdy dashboard.enabled jest
włączone. Po zmianie lokalnego YAML uruchom bash apply-config.sh. Do aktualizacji
kodu uruchom bash upgrade.sh z czystego checkoutu i gałęzi śledzącej upstream.

Oba skrypty korzystają ze wspólnej blokady, zapisują kopię jednostek i instalują
definicje usług. Upgrade pobiera kod przez git pull --ff-only, waliduje YAML
nową wersją i sprawdza aktualny stan SQLite bez zapisu. Tworzy kopię bazy
dopiero wtedy, gdy potrzebna jest migracja lub brakuje kanałów pomiarowych.
Aktualizacja samego kodu lub dashboardu przy aktualnej bazie pomija kopię
i migrację. Apply-config wykonuje kopię istniejącej bazy przed zastosowaniem
konfiguracji.
Test końcowy sprawdza nowy zapis co najmniej jednego aktywnego czujnika
i odpowiedzi włączonego API. Usterkę OLED skrypt zgłasza osobno.
Skrypty pozostawiają lokalny YAML na dysku.

Po błędzie upgrade.sh próbuje przywrócić poprzedni commit, definicje i stan
usług. Kopia w /var/lib/iot-sensors/backup-* zawiera plik commit, definicje
sprzed aktualizacji, stan włączenia i plik .active każdej działającej jednostki.
Po błędzie apply-config.sh na dysku pozostaje edytowany YAML. Aby wrócić do
poprzednich ustawień urządzenia, przywróć własną kopię YAML i uruchom
apply-config.sh. Skrypt zgłosi również konflikt z aktywną usługą, jeśli
jej definicja w /etc/systemd/system jest lokalnym dowiązaniem lub maską.

Przy ręcznym rollbacku zatrzymaj te usługi, które istnieją. Przejdź do
zapisanego commita, np. git switch --detach "$(cat "$backup_dir/commit")",
lub przy pierwszym wdrożeniu przełącz poprzednią gałąź. Przywróć pliki
*.service z katalogu kopii do /etc/systemd/system. Usuń plik jednostki, która
nie istniała przed aktualizacją, po jej wyłączeniu przez systemctl disable.
Wykonaj sudo systemctl daemon-reload. Na podstawie *.enabled przywróć włączenie
przy starcie systemu i uruchom jednostki oznaczone plikami *.active.
Przed następnym upgrade.sh przełącz się z odłączonego HEAD na gałąź z upstreamem.

### Backup i historia

Schemat 1 przechowuje wszystkie pomiary w sensor_values. Migracja przenosi
historyczne temperatury LM75A do kanału 1, aktualizuje widok all_measurements
i usuwa tabelę measurements w jednej transakcji. Gdy timestamp występuje
kilka razy, pierwszeństwo ma wartość już w sensor_values, a wśród starych
wierszy ten z najwyższym id. Oryginalne wiersze pozostają w kopii sprzed
migracji. Dashboard, API i OLED wczytują pomiary ze wspólnej tabeli.

#### Pierwsza aktualizacja ze schematu 0 do 1

Uruchom nowy skrypt wdrożeniowy z kopii poza checkoutem, kiedy Pi ma jeszcze
stary commit. Dzięki temu skrypt najpierw zatrzyma stare usługi i zrobi backup,
a w razie błędu przywróci stary układ bazy przed cofnięciem kodu. Przy tym
rollbacku nowe pomiary LM75A zapisane podczas wdrożenia wrócą do starej
tabeli. Polecenia zakładają, że upstream zawiera już tę wersję.

~~~bash
cd /opt/IoT_home_sensors
git fetch
launcher=$(mktemp -d)
git show '@{upstream}:upgrade.sh' > "$launcher/upgrade.sh"
git show '@{upstream}:deploy-common.sh' > "$launcher/deploy-common.sh"
bash "$launcher/upgrade.sh"
~~~

Kolejne aktualizacje wykonuj zwykłym bash upgrade.sh. Jeśli uruchomisz stary
skrypt bezpośrednio przy pierwszym przejściu, migracja przerwie się przed
zmianą bazy, ponieważ polecenie nie wskazuje kopii przez --migration-backup.

Przy dodawaniu migracji schematu lub danych zwiększ SCHEMA_VERSION w schema.py.
Upgrade porównuje tę wartość z PRAGMA user_version w SQLite. Po udanej
migracji wersja jest zapisywana w tej samej transakcji co zmiany w bazie.

Ręczny backup jako admin, przy aktywnych lub zatrzymanych usługach:

~~~bash
snapshot=$(mktemp -d /var/lib/iot-sensors/manual-XXXXXXXX)
/usr/bin/python3 schema.py --backup "$snapshot/temperature.db"
~~~

Kopie są tworzone przez SQLite Backup API i weryfikowane przez PRAGMA quick_check.
Rollback kodu zachowuje bieżącą bazę. Gdy konieczne jest odzyskanie danych,
zatrzymaj wszystkie procesy korzystające z bazy i odłóż obok bieżący plik oraz
jego pliki -wal i -shm, jeśli istnieją. Zaimportuj wybrany backup przez
schema.py --import-from i zastosuj konfigurację przez apply-config.sh.

Migracja zachowuje format widoku all_measurements i numery kanałów 1–6
(LM75A temperatura, AHT20 temperatura i wilgotność, BMP280 temperatura
i ciśnienie, BH1750 światło). Nowe kanały mają klucz urządzenia, instancji
i metryki. Zmiana pola name lub wyłączenie sensora zachowuje dane historyczne.

## API i wykres

| Trasa | Wynik |
| --- | --- |
| GET /api/v1/device | Nazwa, lokalizacja, strefa, metryki i stan włączenia czujników oraz ustawienia widoku |
| GET /api/v1/channels | `device_id` oraz katalog z polami `channel_id`, `sensor_id`, `sensor_type`, `sensor_name`, `metric`, `unit` i `enabled`. |
| GET /api/v1/measurements/latest | Obiekt measurements według instancji oraz calculated z wynikami lub null |
| GET /api/v1/measurements/history?sensor=aht20&metric=temperature&hours=24 | Historia zakończonych minut. Opcjonalne since w minutach Unix do pobierania przyrostowego. |
| GET /api/v1/measurements/raw | Surowe próbki bieżącego urządzenia w kolejności rosnącej według czasu i numeru kanału. |
| GET /api/v1/health | Status ok, partial, no_data lub critical (HTTP 503). Czujnik może mieć stan ok, partial, unavailable albo disabled. |
| GET /station/latest, /station/summary | Zgodny format v4 z tablicą sześciu kanałów, mapowanych dla bieżącego urządzenia przez klucze lm75a, aht20, bmp280 i bh1750. |
| GET /station/history?channel=6, /dashboard-minutes | Zgodna historia kanałów 2–6 oraz 1. |
| /docs | Dokumentacja FastAPI |

Katalog kanałów zwraca rzeczywiste identyfikatory SQLite, także dla wyłączonych czujników. Skrypt aktualizacji uzupełnia brakujące wpisy w `sensor_channels` bez zmiany wcześniejszych numerów i pomiarów.

Endpoint surowych pomiarów przyjmuje wymagany parametr `after_timestamp`
w ISO 8601 UTC (`Z` albo `+00:00`), opcjonalny `after_channel_id`
(domyślnie 0) i `limit` z zakresu 1–1000 (domyślnie 1000). Para
`(after_timestamp, after_channel_id)` jest wyłączną granicą strony.
Po zapisaniu strony podaj czas i kanał jej ostatniej próbki w kolejnym żądaniu.
`has_more` wskazuje, że w momencie odczytu była już dostępna następna strona.
Przy pustej stronie zachowaj dotychczasową pozycję i odpytaj ponownie później.
Przykładowa odpowiedź dla profilu Poddasza

```json
{
  "device_id": "pizerow",
  "has_more": false,
  "measurements": [
    {"channel_id": 2, "timestamp": "2027-01-01T10:15:20+00:00", "value": 21.7, "unit": "°C"},
    {"channel_id": 3, "timestamp": "2027-01-01T10:15:20+00:00", "value": 54.2, "unit": "%"}
  ]
}
```

Wyniki zawierają oryginalny czas, wartość i jednostkę zapisane w SQLite.
Utrzymuj zsynchronizowany zegar stacji. Po cofnięciu zegara próbka z czasem
sprzed już przesłanej pozycji może zostać pominięta przez odczyt przyrostowy.

Historia minutowa zawiera wiersze [minuta Unix, średnia, liczba próbek, minimum,
maksimum]. Dashboard używa centrowanego wygładzania z symetrycznym
zmniejszaniem okna przy końcach i lukach. Parzyste okna mają połówkowe wagi
na skrajach. Minimum i maksimum pochodzą z surowych próbek. Średnia
uwzględnia liczbę próbek w każdej minucie.
Różnice względem głównej temperatury są liczone dla pomiarów z tego samego cyklu.

Obliczenia wilgotności używają wzoru Magnusa i aktualnych danych z tego samego
cyklu. Trend ciśnienia to regresja liniowa średnich z minut. Dla 6 h wymaga
co najmniej 324 minut z danymi i rozpiętości 354 min.

Margines do punktu rosy to temperatura powietrza minus punkt rosy, wyświetlana
z dokładnością do 0,1°C. API zwraca go w polu calculated.dew_point_margin.
Pole calculated.dew_point_margin_status ma wartości normal (od 5°C), warning
(od 2°C do poniżej 5°C) lub alarm (poniżej 2°C), przy domyślnych progach
i bez wcześniejszego ostrzeżenia. Przy spadku marginesu sygnalizacja działa od
razu. Po alarmie margines musi wzrosnąć do co najmniej 2,5°C, a powrót ze
stanu ostrzeżenia lub alarmu do normalnego wymaga co najmniej 5,5°C.
Ocena progów używa wartości przed zaokrągleniem.

Stan histerezy jest wspólny dla klientów API i aktualizowany przy pobraniu
najnowszych pomiarów. Jest przechowywany w pamięci do restartu API. Brak lub
nieaktualność danych daje null w obu polach i wstrzymuje zmianę stanu.
Wartości pochodne i stan sygnalizacji nie są zapisywane w SQLite.

API nadal dołącza dodatkowe trasy z opcjonalnego, lokalnego legacy_v3.py
obok api.py, jeśli ich ścieżki są wolne. Kopię tego modułu trzymaj poza repozytorium.

## Diagnostyka

| Objaw | Co sprawdzić |
| --- | --- |
| Walidacja YAML kończy się błędem | Uruchom config.py --validate. Sprawdź ścieżkę, wcięcia, klucze, wielkość liter i zależności komponentów. |
| Brak świeżych pomiarów | Sprawdź journalctl -u temperature.service. Po zatrzymaniu usługi sprawdź ls /dev/i2c-*, adresy, okablowanie i przetestuj aktywne czujniki poleceniem python3 main.py --probe. |
| API zgłasza critical | Sprawdź dostęp użytkownika admin do katalogu i pliku bazy oraz wykonanie migracji. |
| Ekran jest pusty lub pokazuje kreski | Sprawdź journalctl -u temperature-display.service, biblioteki OLED oraz stan i źródła w API. |
| Historia dotychczasowej stacji wygląda na pustą | Porównaj storage.database i device.id z dotychczasowym wdrożeniem. Dla historycznych danych zachowaj klucze instancji i device.id: pizerow. |

## Dodawanie sterownika i testy

1. Utwórz moduł w sensors/ z klasą przyjmującą numer magistrali i adres.
   W initialize otwórz połączenie przez sensors/i2c.py, a w close zamknij
   uchwyt. W read zwróć słownik według metryk i zgłaszaj OSError lub
   ValueError, kiedy odczyt się nie powiedzie.
2. Dodaj klasę i obsługiwane metryki do DRIVERS w sensors/registry.py.
   Nowy kanał powstanie po dodaniu instancji do YAML i wykonaniu migracji.
3. Dodaj test z atrapą I²C i przykładową ramką danych od producenta.

Testy na komputerze deweloperskim (Python 3.11+, SQLite 3.38+).

~~~bash
python -m pip install "pydantic>=2,<3" pyyaml fastapi httpx tzdata
python -m unittest -v
node dashboard/tests/test_window.js
node dashboard/tests/test_dashboard.js
~~~

Pakiet tzdata zapewnia strefy IANA na Windows. Node.js, httpx i atrapy sprzętu
są potrzebne do testów poza stacją.
