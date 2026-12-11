# JMHZ Converter

Lokální desktopový **prototyp** pro moderní Windows, Python 3.12+, PySide6.
Pro Windows 7 SP1 x86 je připravené společné jádro a hlavní GUI Qt5 pro Python 3.8,
ověřené zatím na Linuxu. Windows EXE ani provozní kompatibilita obou sestav nejsou potvrzené.
Obsahuje první analýzu, pracovní návrh CSV a základ aplikace. **Není dokončené P0
a nevytváří XML připravené k podání.** Dodané podklady 2026/2027 jsou evidované,
porovnané a jejich XSD se lokálně kompilují. Původ a účinnost celých sad stále
vyžadují doložený přezkum. Žádné smyšlené elementy JMHZ nejsou implementovány.

- [Analýza, CSV → interní model, součty, omezení a plán](docs/analysis.md)
- [Formát a příklady mapovacích pravidel](docs/mapping.md)
- [Syntetický CSV vstup](config/example.csv)
- [Sestavení a ověření na Windows](docs/windows.md)
- [Ruční import XSD a porovnání definic](docs/definitions.md)
- [Co ručně stáhnout z ČSSZ/MPSV](docs/manual-downloads.md)
- [Složka oficiálních podkladů a manifest](schemas/official/README.md)
- [Inventura a rozdíly dodaných verzí, účinnost a omezení](docs/official-comparison.md)
- [Příjem dokumentů a skutečná XSD validace přes UI/CLI](docs/official-intake.md)
- [Doložený pracovní podklad CSV → XML](docs/csv-jmhz-evidence.md)
- [Návrh Windows 7 SP1 x86 vedle moderní varianty](docs/windows7-design.md)
- [Nový pracovní převod CSV/XLSX → XML a potřebné sloupce](docs/conversion-stage.md)
- [Společné jádro a platformní adaptéry](docs/conversion-architecture.md)
- [Číslované položky, více PP, řádkové výpočty a interní revize](docs/numbered-payroll.md)
- [Externí offline balíčky definic a jejich ověřování](docs/offline-definition-packages.md)
- [Organizace, měsíční importy, oddělená data a historie](docs/organizations.md)
- [Doložené alternativy identifikace cizinců a nulové příjmy](docs/workforce-evidence.md)
- [Pracovní generátor HPP/DPČ/DPP, analýza obou verzí a otevřená pravidla](docs/employee-generator.md)
- [Plán zabezpečení a šifrování lokálních mzdových databází](docs/payroll-database-security.md)
- [Celý pracovní měsíční paket, součty, plány oprav a zálohy](docs/monthly-stage.md)
- [CSV Pascal/DOS bez zásahu do mzdové databáze](docs/pascal-dos-export.md)
- [Dvě Windows sestavy: kandidátní verze, offline build a přejímka](docs/windows-preview-build.md)
- [Český návod k prvnímu spuštění a syntetické ukázce](docs/first-run-windows.md)
- [Krátká ruční přejímka Win7 x86 / Win11 x64](docs/windows-acceptance.md)
- [Načítání odpovědí ČSSZ: protokoly DIS a přílohy](docs/cssz-receipts.md)
- [Pracovní integrace odesílání JMHZ přes ISDS](docs/isds-sending.md)
- [Sledování nálezů, oprav a navazujících odpovědí](docs/correction-tracking.md)
- [Opravy prvního testu Windows 11, výsledky a opakování sestavení](docs/windows11-test-fixes.md)

- [PR #10: obnova, interní verze a plány – příčiny a ruční ověření](docs/windows11-pr10.md)
- [Technický, bezpečnostní a funkční audit k 10. prosinci 2026](docs/audit-2026-12-10.md)
- [Předprodukční audit PR #14 a podmínky vydání](docs/preproduction-pr14.md)
- [Přejímka testovacího balíčku na čisté stanici Windows 11](docs/windows11-preproduction-acceptance.md)
- [Šifrované úložiště Windows 11, migrace a obnova](docs/encrypted-storage.md)
- [Závěrečný audit PR #15, nativní verze a retence](docs/security-audit-pr15.md)

## Spuštění

Pro Windows 11 x64 použijte ověřený distribuční ZIP nebo postup pro vytvoření a instalaci vlastního wheelhouse. Chráněná zdrojová instalace vyžaduje wheel SQLCipher sestavený z připnutých zdrojů. [Postup sestavení](docs/windows-preview-build.md)

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install --no-deps --no-index --find-links C:\JMHZBuild\wheels11 --require-hashes -r C:\JMHZBuild\requirements-hashed.lock
.venv\Scripts\python -m app
.venv\Scripts\python -m pytest -q
```

Linux / cloud se sestavením všech testů. Kompilace vyžaduje C toolchain, `make`, Tcl a Perl.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --require-hashes -r requirements-cloud.lock
.venv/bin/python packaging/build_sqlcipher.py /tmp/jmhz-amalgamation
.venv/bin/python packaging/build_sqlcipher.py /tmp/jmhz-wheels --amalgamation /tmp/jmhz-amalgamation
.venv/bin/python -m pip install --no-index --no-deps /tmp/jmhz-wheels/sqlcipher3-*.whl
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python -m pytest -q
.venv/bin/python -m app
```

V cloudu bez displeje použijte pro testy `QT_QPA_PLATFORM=offscreen`.
Na Windows je nutné desktopové spuštění ověřit samostatně; zde byly ověřeny Linux
a Qt offscreen. Linuxová sestava PyInstaller nevytváří Windows EXE.

Izolovanou syntetickou ukázku lze otevřít také ze zdrojů:
`python -m app --demo --demo-directory NOVY_ADRESAR`.
`python -m app --self-test --report NOVY_REPORT.json` ověří zabalené zdroje,
CP1250 importy, výpočty, organizace, historii, skutečná XSD, offline definice,
zálohu/obnovu a GUI. Test používá pouze dočasná syntetická data a nečte běžnou DB.
Stejné parametry jsou připravené pro oba cílové EXE; výsledky na Windows zatím chybějí.

## Práce s prototypem

Výchozí okno nyní nabízí registr organizací s IČO/VS a měsíční přehled.
Vyberte organizaci a měsíc, nastavte společný profil (případně výjimku pro
organizaci), importujte CSV/XLSX a spusťte kontrolu. Každá organizace má vlastní
databázi a historii; nový import nepřepisuje starší data. Období a identifikace
zaměstnavatele v exportu se kontrolují proti výběru. Nulové a neznámé příjmy
zůstávají v importu rozlišené. Podrobný postup a pracovní šablona pro
HPP/DPP/DPČ jsou v [návodu organizací](docs/organizations.md).
Volba Pracovní XML nyní nabízí `bezPriznaku` pro doložený rozsah HPP/DPČ/DPP
s jedním ELDP úsekem na řádek. XSD kontrola obou verzí a část metodiky fungují,
ale úplné podání, všechny interakce a potvrzené mzdové mapování ještě chybějí.
Scénář `jinyPrijem` běžné zaměstnance nenahrazuje. Finální export je blokovaný.
Volba Celý měsíční paket přidává skutečné souhrny zaměstnavatele a PVPOJ,
výslovně doložené součtové rovnice a jejich kontrolu. Výchozí CSV je Windows-1250
s `;` podle potvrzeného Pascal/DOS zdroje. Databáze ani výpočetní jádro mzdového
systému se nemění. Pracovní návaznosti oprav a záloha/obnova jsou
oddělené od skutečného podání a jeho přijetí.

Původní nástroje lze otevřít nad vybraným importem; jejich pracovní postup zůstává:

1. Na kartě Import dat vyberte CSV/XLSX, případně kódování a oddělovač CSV.
2. Prohlédněte textové hodnoty v náhledu. Identifikátor `000001` zůstane zachován.
3. Na kartě Mapování upravte deklarativní pravidla a případně uložte profil JSON.
4. V Kontrole dat zvolte očekávané období a spusťte kontrolu; dvojklik na nález
   otevře zdrojový řádek. Součty mají vlastní kartu.
5. V Definicích JMHZ lze importovat celý `schemas/official/manifest.json` nebo
   jednotlivá XSD, XLSX, ZIP, číselníky CSV a metodiku PDF/TXT/MD/JSON a porovnat
   dvě verze stejného typu. Původ zůstává NEOVĚŘEN;
   technická kontrola se eviduje odděleně. Význam metodiky a dopad na mapování
   nejsou automaticky vyhodnoceny.
6. V Generování XML lze vybrat dodaný XSD balíček a zkontrolovat XML soubor.
   Nově lze také připravit pracovní XML scénáře jinyPrijem přes vlastní profil
   a parametry z `config/conversion/`; návod a chybějící vstupy jsou výše.
   Finální mzdový export je blokovaný; XSD úspěch sám není metodická validace.
7. V Mapování otevřete Číslované položky pro obecnou analýzu jednoho řádku za PP:
   pracovní JSON nebo ověřený offline ZIP, období, interní revize, párování a
   primární PP, přesné součty a porovnání s kontrolními částkami exportu.
   Čísla položek a vzorce v šabloně vyžadují potvrzení skutečným mzdovým exportem.
   Nové číslované mapování na pracovní XML lze použít přes CLI/API; návod je výše.

CSV: UTF-8 (i BOM) nebo Windows-1250, oddělovače `; , TAB |`, čárka/tečka
v částkách, citování a vícerádkové buňky. Nekonzistentní tabulka je odmítnuta.
XLSX: aktivní list, textové hlavičky, částky jako text nebo číslo; vzorce,
datumové, logické a chybové buňky jsou odmítnuty. Identifikátory musejí být textové
už v Excelu: číselný zdroj pro employee_id vyvolá chybu mapování i při přejmenování
sloupce nebo skládání identifikátoru. Číselná nula částky se nezamění za prázdnou
buňku. Peníze se dále počítají přes Decimal, ale aplikace nemůže obnovit přesnost
nebo počáteční nuly ztracené před exportem v Excelu; pro plnou přesnost použijte text.
Limit vstupu 25 MiB a 100 000 záznamů; rozbalený XLSX nejvýše 100 MiB.
Velké soubory zpracovává aktuální UI synchronně; stránkování patří do další etapy.

## Ověřený rozsah a další práce

Testy pokrývají kódování/oddělovače, zachování nul, XLSX a odmítnutí vzorců,
vadné CSV, mapovací operace a profily, duplicity, chybějící údaje, období,
Decimal a součty, ruční import XSD, metadata/hash a strukturální diff, detekci
poškození uloženého obsahu, SQLite a průchod UI včetně knihovny definic.
XML testy používají syntetické XSD i dodaná skutečná XSD se synteticky generovaným
XML: ověřují kompilaci, správný i nesprávný měsíc, namespace a bezpečný resolver.
Nejde o ověření úplného mzdového podání nebo metodiky.
Jádro odmítá DTD a externí zdroje; finální generátor vždy vyvolá ExportBlocked.

Chybí zejména doložený přezkum původu a účinnosti sad, úplné mapování a metodická validace,
generátor úplného mzdového JMHZ,
metodické porovnání a dopad na mapování, potvrzení čísel položek a vzorců ze
skutečného mzdového exportu, datumové transformace a ověření EXE na Windows.
P1 a P2 nejsou implementovány. Podrobný postup a otevřené otázky jsou v analýze.

## Soukromí

Výchozí pracovní XML se neodesílá; odesílací modul ISDS je blokován kontrolou `submission_ready` a vyžaduje výslovné potvrzení uživatelem. Aplikace neobsahuje telemetrii.
Nový organizační workflow po explicitním importu ukládá mzdové řádky, kontroly
a pracovní XML do samostatných lokálních databází organizací. Běžné spuštění
moderní aplikace ve Windows používá šifrované úložiště s DPAPI a přenosnými
šifrovanými zálohami. Syntetická ukázka a starší pracovní režimy mají původní
formát. Produkční používání zůstává NO-GO. [Postup a podmínky](docs/encrypted-storage.md)
Starý samostatný analyzátor zůstává v paměti; jeho volitelná evidence revizí
ukládá jen metadata zakázek a hash definic. Výpisy parserů s možným osobním
obsahem se nezobrazují do logů. Výslovně uložené pracovní XML obsahuje osobní
údaje; není diagnostickým logem a je nutné ho chránit.
Používejte chráněný uživatelský účet, zabezpečený disk a syntetická testovací data.
