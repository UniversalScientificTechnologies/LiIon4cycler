# Zjištěné poznatky

Souhrn toho, co se ukázalo při oživování a prvních testech LiIon4cycleru (listopad 2026).
Popis zařízení a návod k použití skriptů je v [README.md](README.md).

## USB převodník CP2112 (USBI2C01)

- Linuxový ovladač `hid_cp2112` vytvoří I2C sběrnici `/dev/i2c-N`. Skripty ji používají přímo přes ioctl `I2C_RDWR`, žádné další knihovny nejsou potřeba.
- GPIO se ovládají přes `/dev/hidrawN` pomocí HID feature reportů:

  | Report | Funkce |
  |---|---|
  | `0x02` | konfigurace GPIO (směr, push-pull) |
  | `0x03` | čtení úrovní GPIO |
  | `0x04` | nastavení výstupů GPIO |

- Stav výstupů GPIO zůstává nastavený, dokud má převodník napájení z USB. Po odpojení USB nebo po resetu převodníku jsou piny vstupy.
- **Signál /CE nabíječek má pull-down (R11), takže nabíječky ve výchozím stavu nabíjejí.** Po připojení USB nebo po pádu skriptu bez úklidu se mohou samy rozběhnout. Před připojením článků nebo zdrojů proto spusť `alloff.py`. Na konci práce nejdřív odpoj články nebo napájení nabíječek, teprve potom USB.
- Každý převodník má v USB sériové číslo (v sysfs `HID_UNIQ`, např. `00A59BFD`). Podle něj se rozlišuje více cyclerů na jednom počítači.
- Dva programy na jedné sběrnici si navzájem přepínají multiplexer a čtou nesmyslné hodnoty, jednou kvůli tomu na pozadí běžel starý `cycling.py`. Skripty proto drží zámek `/tmp/liion4cycler-<serial>.lock` a na jednom cycleru může běžet jen jeden z nich.

## Spínání zátěží (PCA9531, I2CPWM01)

- Výstupy jsou open-drain. Kombinace `LSx = 01` stáhne výstup do L, `00` ho uvolní (Hi-Z) a výstup je pak v H díky pull-upu z propojek J6–J13.
- LED0–LED3 jsou indikační LED (svítí při L), LED4–LED7 spínají zátěže (**L = vypnuto, H = zapnuto**). Bezpečný stav je maska `FETS_OFF = 0xF0` (LS0/LS1 = `0x00`/`0x55`).
- Zátěže se spínají staticky, střídavé (AC-vázané) ovládání se nepoužívá kvůli chybějícímu modulu. **Nic je tedy nevypne, když program spadne.** PCA9531 si drží poslední stav, dokud se znovu nenastaví nebo dokud se modul nevypne.

## Gauge BQ34Z100 – dvě verze firmware

Na deskách LION1CELL01B jsou dvě verze firmware se **zcela odlišným rozložením data flash**:

| | FW 0x0016 (ch0–ch2) | FW 0x0006 (ch3) |
|---|---|---|
| Datasheet | SLUSAU1C (2021) | SLUSAU1B (prosinec 2012), [kopie](https://datasheet.octopart.com/BQ34Z100PW-Texas-Instruments-datasheet-48268044.pdf) |
| Okamžitý proud | registr `Current()` 0x10 | podpříkaz `Control()` CURRENT 0x0018 (registr 0x10 vrací 0) |
| Design Capacity / Design Energy | 48/11, 48/13 | 48/21, 48/23 |
| Cell Charge Voltage | 48/17, 48/19 | 48/28, 48/30 |
| Cell Terminate Voltage | 80/53 | 80/67 |
| Qmax, Cycle Count, Update Status | 82/0, 82/2, 82/4 | stejné |
| LED_Comm, počet článků, Pack Configuration | 64/4, 64/7, 64/0 | stejné |
| Ra tabulky | 88, 89 | stejné |

- Verzi firmware vrací `Control()` 0x0002. `hwtest.py` a `cycling.py` ji vždy nejdřív zjistí a podle ní zvolí konfiguraci (`GAUGE_CONFIGS`) i registry. U neznámé verze vypíšou varování a gauge nekonfigurují.
- **Zápis konfigurace pro FW 0x0016 do gauge s FW 0x0006 poškodil data flash.** Hodnoty se zapsaly do jiných polí, mimo jiné Manufacture Date, Cycle Count, CC Threshold a nezdokumentované pole 80/53. Konfigurace `GAUGE_CONFIG_FW0006` je opravuje: obnoví výchozí hodnoty od TI a CC Threshold na 90 % Design Capacity. Původní hodnotu 0x1400 pole 80/53 jsem odvodil z uspořádání bloku.
- Data flash je trvalá paměť, takže konfigurace přežije vyjmutí článku i odpojení napájení. Ztratí se jen průběžné hodnoty v RAM.
- Zápis do flash vyžaduje napětí článku nad ≈ 2,9 V (výchozí Flash Update OK Cell Volt je 2800 mV). Po změně se gauge resetuje podpříkazem `Control()` 0x0041. Během restartu se z gauge nečte.
- `AverageCurrent()` (0x0A) je filtrovaný proud s časovou konstantou τ ≈ 15 s. Pro měření odporu se nehodí, je potřeba okamžitý proud.
- Hodnoty v data flash jsou big-endian. Pozor na bitové masky u dvoubajtových polí: bity RSNS v horním bajtu Pack Configuration mají masku `0x0700`, ne `0x0007`.

## Usínání gauge (SLEEP)

- Když průměrný proud klesne pod Sleep Current (výchozí 10 mA), gauge usne a měří jen jednou za 20 s. Po zapnutí zátěže pak hodnoty až 20 s neodpovídají skutečnosti.
- Gauge má probouzet komparátor proudu (Pack Configuration `[IWAKE RSNS1 RSNS0]`). **Na ch0, ch2 a ch3 byl vypnutý (RSNS = 00)**, výchozí stav od TI je 001 a ten měl jen ch1. Po nastavení 001 (práh 1,25 mV na bočníku) se všechny gauge probudí do ≈ 1,5 s po zapnutí zátěže.
- U FW 0x0006 funguje bit `[SLEEP]` v Pack Configuration a gauge po jeho vynulování neusíná vůbec.
- U FW 0x0016 gauge usíná i s nulovým bitem 5 a i se Sleep Current = 0, protože klidový proud je přesně 0 mA (deadband). Zůstává proto jen rychlé probouzení komparátorem.
- Sleep Current se má nechat na 10 mA. Hodnota 0 by vypnula automatickou kalibraci nuly měření proudu (CC offset).

## Naučené hodnoty (Impedance Track)

- Gauge si během provozu ukládá do flash naučená data: Qmax 82/0, Cycle Count 82/2, Update Status 82/4 a Ra tabulky v subclass 88/89 (příznak 0xFF55 nebo 0xFFFF znamená „neaktualizováno“). Patří ke konkrétnímu článku, takže je `cycling.py` při startu nastaví zpět na výchozí. Volba `--same-cells` je ponechá.
- Výchozí Ra tabulka (CHEM 0x0107): `105 100 113 143 98 97 108 89 86 85 87 90 110 647 1500`.
- **Všechny gauge mají Update Status 0x00, Impedance Track je tedy vypnutý a nic se neučí.** SoC proto vychází jen z přednastaveného Qmax. Zapnout učení by šlo podpříkazem `Control()` IT_ENABLE 0x0021. Vlastní měření kapacity a odporu na tom nezávisí.

## Nabíječka BQ24103

- Nabíječka nezačne znovu nabíjet, pokud je článek nad prahem pro dobíjení. Jednou to vedlo k falešnému stavu FULL při 4108 mV, kdy článek ve skutečnosti nebyl nabitý. Sekvence vybití → nabití → vybití tomu předchází, protože se vždy nabíjí z vybitého článku.
- **Nabíjecí proud** nastavuje R19 na ISET1: I = 1000 × 1 V / (R_SNS × R19), kde R_SNS = R21 = 0,1 Ω (vzorec a konstanty podle datasheetu BQ24103). Původní R19 = 7k5 dává ≈ 1,33 A. Naměřeno bylo ≈ 2000 mAh za 2,2 h včetně fáze konstantního napětí.
- **Proud předběžného nabíjení a konce nabíjení** nastavuje R18 na ISET2 stejným vzorcem s 0,1 V místo 1 V. Původní R18 = 7k5 dává ≈ 133 mA.
- **Změna na 350 mA** (stejný proud jako vybíjení přes 10 Ω): R19 a R18 se mění na 30,1 kΩ (30k1).
  - R19 = 30k1 dává ≈ 332 mA nabíjecího proudu.
  - R18 = 30k1 dává ≈ 33 mA proudu předběžného nabíjení a konce nabíjení. S původními 133 mA by nabíjení při 350 mA skončilo příliš brzy.
  - Zatím je to provedeno pokusně jen na jedné nabíječce.
- **Bezpečnostní časovač nabíječky** nastavuje C3 na TTC: 2,6 min/nF. Původní C3 = 100 nF dává ≈ 4,3 h. Nabití článku 3500 mAh (LG MJ1) proudem 333 mA trvá ≈ 11,5–12 h z úplně vybitého stavu (samotných 3500 mAh / 333 mA je 10,5 h, k tomu dobíjení konstantním napětím), v testu po úvodním vybití na 3,5 V ≈ 9–10 h. S původním C3 by nabíječka skončila po ≈ 1500 mAh.
  - Proto se C3 mění na 470 nF, časovač pak dává ≈ 20,4 h.
  - Hlavní časový limit hlídá `cycling.py` (`CHARGE_TIMEOUT_S` = 16 h), který po vypršení vypne nabíječku daného kanálu přes /CE. Časovač nabíječky je záloha pro případ, kdy skript neběží (bez USB je /CE stažené na L a nabíječka nabíjí sama).
  - Podle datasheetu (SLUS606P) je povolený rozsah C_TTC 10–220 nF a časovač 25–572 min. **470 nF je mimo specifikaci**; v testu nabíjení 10 h prošlo, ale přesnost časovače není zaručená.
- **Časovač předběžného nabíjení je pevný: t_PRECHG = 24–36 min (typ. 30 min)**, nezávisí na C3. Když článek během něj nedosáhne V_LOWV (≈ 71,4 % z 4,2 V, tedy ≈ 3,0 V), nabíječka se vypne s chybou (proud 0). Sestupná hrana /CE (high → low) chybu i časovače resetuje.
  - Po vybití na 2,5 V se článek zotaví jen na ≈ 2,75 V a proud předběžného nabíjení 33 mA (R18 = 30k1) ho za 30 min nedostane přes 3,0 V. V testu 11.–13. 11. 2026 (cycler 00AC4D02) se tak ch0–ch2 v `CHARGE3` zastavily na 2,94–2,99 V, skript čekal na 16h timeout a test skončil až o 16 h později. Jen ch3 přešel přes 3,0 V v 28. minutě.
  - `cycling.py` proto v `CHARGE` i `CHARGE3` hlídá zastavenou nabíječku: když proud zůstane ≤ 10 mA 120 s a článek není nabitý, přepne /CE high → low a nabíječku tím znovu spustí, nejvýš 4× za jednu fázi nabíjení. Potom nabíjení ukončí (`FAILED: charger stopped`, ve `CHARGE3` `OK, final charge stopped`).

## Úpravy modulů oproti standardní výrobě

Změny, kterými se moduly v cycleru liší od standardně vyráběných MLAB modulů:

| Modul | Součástka / zapojení | Standardně | Upraveno | Důvod |
|---|---|---|---|---|
| LION1CELL01B | R19 (ISET1) | 7k5 (≈ 1,33 A) | 30k1 (≈ 332 mA) | nabíjecí proud jako vybíjecí proud |
| LION1CELL01B | R18 (ISET2) | 7k5 (≈ 133 mA) | 30k1 (≈ 33 mA) | proud předběžného nabíjení a konce nabíjení úměrný nižšímu nabíjecímu proudu |
| LION1CELL01B | C3 (TTC) | 100 nF (≈ 4,3 h) | 470 nF (≈ 20,4 h) | bezpečnostní časovač nabíjení delší než nabití 3500 mAh proudem 333 mA |

Výměna R18, R19 a C3 je zatím provedená jen pokusně na jedné nabíječce (viz [TODO.md](TODO.md)).

## Měření kapacity a vnitřního odporu

- **Kapacita** se počítá sčítáním okamžitého proudu z gauge během vybíjení ze stavu plného nabití. Výsledek souhlasil s `RemainingCapacity()` gauge na 2–3 %.
- Vybíjení do 3,5 V pod zátěží nevybije článek celý, zůstává podstatná část kapacity. Pro srovnání s katalogovou kapacitou je potřeba vybíjet níž.
- Proto se od listopadu 2026 vybíjí ve dvou úrovních:
  - Úvodní vybití (definovaný výchozí stav před nabitím) končí na 3,5 V (`--empty-pre`).
  - Vybití pro měření kapacity končí na 2,5 V (`--empty`), což je konečné napětí vybíjení podle datasheetu LG MJ1 (do 10. 11. 2026 to bylo 2,8 V). Výsledky změřené s různým konečným napětím (3,5 V, 2,8 V, 2,5 V) nejsou srovnatelné; konec vybíjení je v `results.csv` ve sloupci `empty_mV`.
- Po vybití na 2,5 V se 10 min zapisuje do logu, jak se napětí bez zátěže zotavuje (stav `REST3`). Do výpočtů se nepoužívá.
- Potom se článek dobije, dokud napětí při nabíjení nedosáhne 3,5 V (stav `CHARGE3`), a test skončí. Článek tak nezůstane hluboko vybitý a má napětí vhodné pro zápis do data flash gauge (nad ≈ 2,9 V) při dalším spuštění. Přesné transportní napětí nastaví `transport.py`.
- **DC vnitřní odpor:** během vybíjení se zátěž každých 5 min odpojí a odpor se spočte jako R = (U_off − U_on) / (I_off − I_on). Započítávají se do něj i kontakty, vodiče a bočník. Hodnoty níže jsou z prvních testů, kdy se zátěž odpojovala jen na ≈ 2 s:

  | Kanál | Odpor |
  |---|---|
  | ch0 | 119–123 mΩ |
  | ch1 | 109–113 mΩ |
  | ch2 | 100–113 mΩ |
  | ch3 | ≈ 144 mΩ |

- **Délka odpojení zátěže je 3 s** (`--rint-off`, zapisuje se do `results.csv` jako `R_pulse_s`). Po odpojení napětí nejdřív skočí o ohmickou složku a pak ještě pomalu roste, takže naměřený odpor závisí na délce pulzu: 1 s dává nejnižší hodnotu, 10 s (HPPC) nejvyšší.
  - Gauge aktualizuje hodnoty jednou za sekundu a proud průměruje přes celou sekundu. Hodnota „po 3 s“ tedy pochází z intervalu 2–3 s po odpojení.
  - Při původních ≈ 2 s kolísala skutečná doba mezi 1 a 2 s, kde se napětí mění nejrychleji. To přidávalo rozptyl a pravděpodobně to způsobilo odlehlé hodnoty 93,9 a 83,5 mΩ na ch2.
  - Napětí bez zátěže se čte v přesný čas nezávisle na 2s cyklu měření.
  - Výsledky naměřené s různou délkou pulzu nejsou srovnatelné.

## Kalibrace měření

Od 13. 11. 2026 se kalibruje stolním multimetrem **Rigol DM3058** (v. č. DM3L202700203) s kalibračním listem **OTK26269-C6331-BAC**. Korekce je uložená v `calibration.csv`. Hodnoty gauge jsou surové (nekalibrované), proud se měřil při ≈ 300–330 mA.

| Cycler | Kanál | Napětí gauge → DM3058 | Proud gauge → DM3058 | Zisk U | Zisk I |
|---|---|---|---|---|---|
| 00AC4D02 | ch0 | 3,182 → 3,1852 V | 304 → 301 mA | 1,001006 | 0,990132 |
| 00AC4D02 | ch1 | 3,126 → 3,1317 V | 305 → 301 mA | 1,001823 | 0,986885 |
| 00AC4D02 | ch2 | 3,132 → 3,1354 V | 301 → 298 mA | 1,001086 | 0,990033 |
| 00AC4D02 | ch3 | 3,375 → 3,3784 V | 292 → 285 mA | 1,001007 | 0,976027 |
| 00A59BFD | ch0 | 3,591 → 3,5946 V | 326 → 316 mA | 1,001003 | 0,969325 |
| 00A59BFD | ch1 | 3,593 → 3,5955 V | 322 → 318 mA | 1,000696 | 0,987578 |
| 00A59BFD | ch2 | 3,586 → 3,5921 V | 316 → 313 mA | 1,001701 | 0,990506 |
| 00A59BFD | ch3 | 3,590 → 3,5944 V | 327 → 320 mA | 1,001226 | 0,978593 |

- Gauge měří napětí o 0,07–0,18 % nižší než DM3058 a proud o 1,0–3,2 % vyšší.
- Kalibrace je jednobodová, offset je 0. Stejný zisk proudu se používá pro nabíjení i vybíjení.
- Rozlišení gauge je 1 mA, takže při ≈ 300 mA je nejistota zisku proudu z jednoho bodu ≈ ±0,3 %.
- 00AC4D02 ch3 je od 16. 11. 2026 nová deska (viz níže), kalibrace z toho dne. Kalibrace původní desky (3,403 → 3,4084 V, 324 → 318 mA, zisky 1,001587 / 0,981481) je v `calibration.csv` jako komentář.
- Původní kalibrace prototypu 00A59BFD z 8. 11. 2026 (UNI-T UT804 bez kalibračního listu, proud 0,6–1,4 A) je v `calibration.csv` ponechaná jako komentář. Zisk proudu z ní se od nové liší až o 1,2 % (ch1). Výsledky před 13. 11. 2026 jsou tedy kalibrované jinak.

## Chyby jednotlivých kanálů (test prohozením článků)

Tři po sobě jdoucí běhy na obou cyklerech: 13. 11. (A), 14. 11. (B) a 15. 11. 2026 (C), vše s kalibrací DM3058 a vybíjením do 2,5 V. V běhu B byly články prohozené mezi kanály 0↔1 a 2↔3, v bězích A a C byly na stejných místech. Každá veličina je proložená modelem *naměřeno = článek + kanál + běh*. Prohazovalo se jen ve dvojicích, takže se dá určit jen rozdíl ch1 − ch0 a ch3 − ch2, ne rozdíl mezi dvojicemi (0,1) a (2,3).

| Cycler | Veličina | ch1 − ch0 | ch3 − ch2 | Rozptyl reziduí |
|---|---|---|---|---|
| 00A59BFD | kapacita | **+19 mAh (+0,56 %)** | +1 mAh | ≈ 1–2 mAh |
| 00A59BFD | energie | +0,05 Wh | −0,01 Wh | 0,01 Wh |
| 00A59BFD | R_dc | +12 ± 6 mΩ | +8 ± 6 mΩ | 7–10 mΩ |
| 00AC4D02 | kapacita | −1 mAh | **−17 mAh (−0,5 %)** | ≈ 1–2 mAh |
| 00AC4D02 | energie | 0 | **−0,14 Wh (−1,1 %)** | 0,01 Wh |
| 00AC4D02 | R_dc | +3 mΩ | **+80 mΩ** | ≈ 3 mΩ |

- **Příčina u 00AC4D02 ch3 (zjištěno 16. 11. 2026):** deska tohoto kanálu měla místo drátové pojistky polymerovou (PTC), která má podstatně větší odpor. Ch3 byl 16. 11. 2026 vyměněn za jinou desku s drátovou pojistkou a nově zkalibrován. Výsledky ch3 z dřívějších běhů jsou zatížené vyšším odporem. U ch2 (≈ +30 mΩ) zatím ověřit, jakou pojistku má.
- **00AC4D02 ch3 má o ≈ 80 mΩ větší sériový odpor než ch2.** Odpor patří kanálu, ne článku: oba články na ch3 ukazují 212–220 mΩ a na ch2 135–140 mΩ. Ch2 má navíc proti ch0/ch1 zhruba +30 mΩ, protože stejné články LG MJ1 mají jinde ≈ 100 mΩ. Napětí se měří za kontakty, takže úbytek ≈ 28 mV při 350 mA snižuje naměřenou energii (−1,1 %). Kapacita je nižší (−0,5 %) pravděpodobně proto, že vybíjení dřív dosáhne konce 2,5 V. **Řešení je opravit hardware**, tj. zkontrolovat kontakt držáku, pájení a vodiče na ch3 (a ch2). Softwarovým odečtením odporu by se chyba kapacity a energie neodstranila.
- **00A59BFD: ch1 dává o 0,56 % vyšší kapacitu než ch0.** Doba vybíjení stejného článku je na obou kanálech prakticky stejná (rozdíl ≈ 0,01 h, tj. na mezi zaokrouhlení). Skutečný proud je tedy stejný a jde o **chybu zisku měření proudu**: jednobodová kalibrace s rozlišením 1 mA má nejistotu ±0,3 % na kanál a ch0 má největší korekci (0,9693). Ze swapu nejde určit, který z kanálů je chybný. Opravit se má `I_gain` přesnější kalibrací (průměr více odečtů, proud ≈ 360 mA), ne empirickou korekcí kapacity.
- Ostatní rozdíly (00A59BFD ch3 − ch2, 00AC4D02 ch1 − ch0) jsou v šumu a kompenzaci nepotřebují.
- Vybíjecí proud se mezi kanály liší až o ≈ 3,5 % (00AC4D02 ch3 341–343 mA, ch2 353–355 mA). Je to vlastnost kanálu a na kapacitu má zanedbatelný vliv.
- **Opakovatelnost:**
  - Rozdíly mezi kanály v rámci jednoho běhu se opakují na 1–2 mAh.
  - Celý běh se ale posouvá společně: A proti C o 22 mAh (00A59BFD, běh A začínal z jiného stavu) a o 9 mAh (00AC4D02). Absolutní kapacita je tedy mezi běhy opakovatelná na ≈ 0,3–0,6 %.
- **R_dc u 00A59BFD kolísá po znovuvložení článku o ±10 mΩ** i při stejném osazení (ch0 96 → 83 mΩ, ch3 120 → 109 mΩ mezi A a C). U 00AC4D02 je to ≈ 3 mΩ. Kontakty v 00A59BFD tedy nejsou stabilní, a to se kompenzovat nedá.

## Rozmístění článků v bězích

Testy běží bez `--cells`, sloupec `cell_id` v `results.csv` je prázdný. Rozmístění článků je proto v souboru [placement.csv](placement.csv), jeden řádek na běh. Odtud ho berou `report.py` a `compare.py`. Doplnění přímo do `results.csv` se neosvědčilo: soubor se přepisuje kopií z měřicího PC (23. 11. 2026 tak zmizelo). Zdrojem jsou záznamy obsluhy, ověřené z dat tam, kde to šlo.

Zápis je osmice v pořadí, v jakém cyklery stojí na stole: cycler 02 (00AC4D02) sloty 3, 2, 1, 0 | cycler FD (00A59BFD) sloty 3, 2, 1, 0. Slot = kanál chN.

| Běh | Start (čas v logu) | 02: s3 s2 s1 s0 \| FD: s3 s2 s1 s0 | Ověření |
|---|---|---|---|
| předběh FD | 9. 11. 16:46 | — \| ? ? ? ? | nezjištěno, `cell_id` prázdné |
| předběh FD | 10. 11. 16:13 | — \| C4 C3 C2 C1 | ch1 podle navazujícího napětí, zbytek podle kapacit a otisku |
| předběh 02 | 11. 11. 23:07 | C4 C3 C2 C1 \| — | navazující napětí, bez kalibrace |
| Run 1 | 13. 11. 16:02 | C4 C3 C2 C1 \| FD3 FD2 FD1 FD0 | 02 z dat |
| Run 2 | 14. 11. 13:55 | C3 C4 C1 C2 \| FD2 FD3 FD0 FD1 | 02 z dat |
| Run 3 | 15. 11. 18:02 | C4 C3 C2 C1 \| FD3 FD2 FD1 FD0 | 02 z dat |
| Run 4 | 16. 11. 18:04 | C2 C1 C4 C3 \| FD1 FD0 FD3 FD2 | 02 z dat, FD jen podle obsluhy |
| Run 5 | 18. 11. 12:39 | 41 42 43 44 \| FD0 FD1 FD2 FD3 | 41–44 vloženy 18. 11. ≈ 13:00 SEČ |
| Run 6 | 19. 11. 13:41 | FD0 FD1 FD2 FD3 \| 41 42 43 44 | sady přesunuté slot na slot |
| FC 1 | 20. 11. 15:48 | FC01 FC02 FC03 FC04 \| FC05 FC06 FC07 FC08 | záznam obsluhy |
| FC 2 | 21. 11. 16:26 | FC09 FC10 FC11 FC12 \| FC13 FC14 FC15 FC16 | záznam obsluhy |
| FC 3 | 22. 11. 16:30 | FC17 FC18 FC19 FC20 \| FC21 FC22 FC23 FC24 | záznam obsluhy (zapsáno jako 17–24) |
| FC 4 | 23. 11. 16:34 | FC25 FC26 FC27 FC28 \| FC29 FC30 FC31 FC32 | záznam obsluhy (zapsáno jako 25–32) |
| FC 5 | 24. 11. 14:35 | FC33 FC34 FC35 FC36 \| FC37 FC38 FC39 FC40 | záznam obsluhy (zapsáno jako 33–40, čas 14:30 UT) |

- Sady: C1–C4 jsou nejstarší články, FD0–FD3 sada z cycleru FD a 41–44 nejnovější články.
- Krátké přerušené pokusy 18. 11. (12:33 a 12:40) mají stejné rozmístění jako Run 5.
- **Časy v logech a v `results.csv` jsou o 1 h za SEČ.** Počítač u cycleru zřejmě běží v UTC.
- **Ověření z dat.** Články C1–C4 se liší kapacitou až o 190 mAh (C4 ≈ 3230, C1 ≈ 3290, C2 a C3 ≈ 3410 mAh) a jejich křivky napětí při vybíjení o 6–13 mV, takže je jde sledovat i přes prohození. Články FD0–FD3 a 41–44 se liší jen o ≈ 1 mV a ≈ 10–20 mAh, tedy méně než kanály. Jejich rozmístění z dat určit nejde, data jen potvrzují, která sada byla ve kterém cycleru.
- V Runu 4 se na 02 (a podle obsluhy i na FD) prohazovalo křížem mezi dvojicemi kanálů. Z tohoto běhu se dá určit i rozdíl mezi dvojicemi (0,1) a (2,3), který samotné prohození v Runu 2 neurčí.

## Srovnání kanálů obou cyklerů

Vyhodnoceno 20. 11. 2026 z Runů 1–6 (48 řádků `results.csv`: stav OK, s kalibrací, vybíjení do 2,5 V) s rozmístěním článků podle předchozí sekce. Tato sekce nahrazuje odhady z testu prohozením článků výše, který uměl určit jen rozdíly uvnitř dvojic kanálů.

**Metoda.** Každá veličina je proložená modelem *naměřeno = článek + kanál + běh*. Vliv běhu je zvlášť pro každý cycler, protože běhy začínaly z různých stavů (Run 1 na FD). Posun mezi cyklery dává Run 6. V něm se obě sady přesunuly slot na slot (41–44 z 02 na FD, FD0–FD3 z FD na 02), takže rozdíl FD − 02 pro slot k je polovina rozdílu změn obou sad mezi Runy 5 a 6. Vliv dne se tím odečte.

**Odchylka kanálu od průměru všech 8 kanálů** (± směrodatná chyba uvnitř cycleru):

| Veličina | 02 s3 | 02 s2 | 02 s1 | 02 s0 | FD s3 | FD s2 | FD s1 | FD s0 |
|---|---|---|---|---|---|---|---|---|
| kapacita (zisk proudu) [%] | +0,17 | −0,02 | −0,19 | −0,12 | +0,05 | +0,07 | **+0,29** | **−0,25** |
| energie [%] | +0,15 | **−0,28** | −0,16 | −0,09 | +0,04 | +0,16 | +0,26 | −0,08 |
| napětí naprázdno po nabití [mV] | +2,3 | **−3,8** | −0,6 | −1,9 | +1,4 | +0,5 | +1,9 | +0,3 |
| DC odpor [mΩ] | +1 | **+27** | 0 | −4 | +2 | −6 | 0 | **−20** |

- Směrodatné chyby uvnitř cycleru: kapacita 0,02–0,04 %, energie 0,04–0,07 %, napětí 0,15–0,25 mV, odpor 2,5–4 mΩ.
- **Posun mezi cyklery (FD − 02)** podle Runu 6. V závorce je rozsah odhadů ze čtyř slotů, které se dobře shodují:
  - kapacita +0,08 % (0,00 až +0,14),
  - energie +0,19 % (+0,05 až +0,30),
  - napětí +2,0 mV (+1,7 až +2,4),
  - odpor −12 mΩ (−5 až −18, nejméně přesné).
- **Šum.** Opakované měření stejného článku se v surových datech liší se směrodatnou odchylkou 0,27 % kapacity. Po odečtení vlivu kanálu a běhu zbude 0,04 % (≈ 1,5 mAh), což je vlastní šum měření kapacity.

**Závěry:**
- **Proud.** Všech 8 kanálů měří proud stejně v rozmezí ±0,3 %. Takový rozptyl odpovídá jednobodové kalibraci s rozlišením 1 mA (±0,3 % na kanál).
  - Největší rozdíl je mezi FD s1 a FD s0 (0,54 %). Souhlasí s 0,56 % z testu prohozením.
  - Cyklery se v průměru liší jen o 0,08 %.
- **Napětí.** Kanály se shodují na −3,8 až +2,3 mV, tedy ≤ 0,1 % při 4,18 V.
  - FD měří v průměru o 2 mV víc než 02.
  - Nejvíc vybočuje 02 s2 (−3,8 mV). Kalibrace byla jednobodová při 3,1–3,6 V, takže u 4,2 V se může projevit chyba zisku.
- **Odpor.**
  - 02 s2 má o ≈ 27 mΩ větší sériový odpor než ostatní kanály. To snižuje i naměřenou energii (−0,28 %). Je to kanál, u kterého je výše doporučeno zkontrolovat pojistku.
  - FD s0 má naopak o ≈ 20 mΩ méně.
  - Ostatní kanály jsou v rozmezí ±6 mΩ. Rozptyl mezi běhy (≈ 6 mΩ) je dán kontakty.
- **Původní deska 02 ch3** (polymerová pojistka, do 15. 11.) vychází na −0,5 % kapacity, −1,4 % energie, −6 mV a +105 mΩ. Výměna desky to odstranila.
- **Absolutní správnost se z těchto dat určit nedá.** Data ukazují jen vzájemnou shodu kanálů. Absolutní měřítko dávají jednobodové kalibrace proti DM3058. Nejlepší odhad skutečné hodnoty je průměr 8 kanálů, protože průměrováním osmi nezávislých kalibrací klesne nejistota zhruba na 0,1 %.
- **Omezení.** Rozdíly mezi dvojicemi kanálů (s0, s1) a (s2, s3) na FD se opírají o rozmístění ve FD v Runu 4, které je známé jen od obsluhy. Rozdíly uvnitř dvojic a posun mezi cyklery na něm nezávisí.

## Korekce DC odporu na kanál (28. 11. 2026)

Odpor běhu je medián pulzů s napětím pod zátěží 3–4 V (`--volts`, stejně v `table.py`). `channel_offsets.py` počítá posun odporu každého kanálu proti průměru 8 kanálů do `r_offsets.csv` a `table.py` ho odečítá ve dvou samostatných sloupcích:

| Kanál | 02.3 | 02.2 | 02.1 | 02.0 | FD.3 | FD.2 | FD.1 | FD.0 |
|---|---|---|---|---|---|---|---|---|
| swap: Runy 1–6, stejné články na více kanálech [mΩ] | −4,7 | +21,9 | −5,0 | −9,7 | +6,7 | −1,1 | +5,4 | −13,5 |
| fc: sada FC01–FC40, průměr pozice − průměr [mΩ] | +23,5 | +26,4 | −1,5 | −8,4 | +5,5 | −3,9 | −6,2 | −35,4 |

- Nejistota je 3–5 mΩ u swap, u fc 0,5 mΩ (FD.0, 02.0) až 10 mΩ (02.3).
- **02.3, FD.0 a FD.1 se mezi 19. 11. a 20. 11. posunuly o 12–28 mΩ.** Korekce swap proto u nich už neplatí. Rozptyl R článků FC: bez korekce 20,7 mΩ, s korekcí swap 16,6 mΩ, s korekcí fc 9,4 mΩ.
- Na stabilních kanálech (02.0, FD.0) se 5 různých článků FC liší jen o 1–1,6 mΩ. Zbylý rozptyl po korekci je tedy hlavně nestabilita kontaktu při vložení článku (02.3 ±22, FD.3 ±11, FD.2 ±10 mΩ) a ta se korigovat nedá.
- Korekce srovná kanály mezi sebou, společný odpor přípravku (kontakty, vodiče, bočník) v hodnotě zůstává.
- Korekce fc předpokládá, že články byly na kanály rozdělené náhodně, a z odporu sady počítá i její posuny. Pro novou sadu je lepší referenční měření: několik článků projde všemi 8 kanály.

## Korekce kontaktu z nárůstu odporu (29. 11. 2026)

- Předpoklad: odpor kontaktu je během jednoho měření konstantní, kdežto odpor článku roste s vybitím. Každý pulz se proloží jako R = C + k·f(DoD). f je společný tvar nárůstu (medián všech článků, 0 při 30–60 %, 1 při 85–95 % vybité kapacity), C je konstantní část (kontakt + stálá část článku), k nárůst článku.
- **k na kontaktu nezávisí.** Průměr k je na všech kanálech 9,6–11,2 mΩ (02.3 a FD.3 vybočují) a stejný článek na různých kanálech dává stejné k (např. 44: 10,7 na 02.0 a 10,0 na FD.0).
- **Jako náhrada DC odporu je k zatím příliš zašuměné.** Na stabilních kanálech se k liší o ±11 %, kdežto odpor korigovaný na slot (korekce FC) jen o 1–2 %. Korigovaný odpor = k × (medián H / medián k) proto šum zesílí asi 10×. V ±15 % je 29 ze 40 článků.
- Předpoklad neplatí, když se kontakt během vybíjení mění: FC01 (+153 %), FC25 (−83 %) a FC05, FC37 na FD.3 (+46 %).
- Zlepšit by šlo hustšími pulzy na konci vybíjení (např. každou minutu pod 3,4 V) a větším proudem pulzu (větší ΔU při rozlišení 1 mV).

## Otevřené body

Otevřené úkoly jsou v [TODO.md](TODO.md).
