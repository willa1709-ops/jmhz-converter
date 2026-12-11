# Přejímka testovacího balíčku na čisté stanici Windows 11 x64

Použijte čistý klientský Windows 11 x64 s aktualizacemi, NTFS a dvěma standardními účty JmhzTester a JmhzProbe. Aplikaci provozujte jako JmhzTester bez zvýšených oprávnění. Připravte výhradně syntetická data. Po stažení ověřeného balíčku pokračujte offline.

## 1. Instalace a identita balíčku

1. Zaznamenejte edici a sestavení Windows, architekturu, DPI, volné místo, verzi PowerShellu, datum a roli účtu. Při kontrole `Get-Command python, py -ErrorAction SilentlyContinue` rozlište skutečně nainstalovaný Python od zástupného příkazu Microsoft Store. Kandidát se přejímá bez samostatně instalovaného Pythonu.
2. Stáhněte artefakt z úspěšného běhu uvedeného v PR. Z vnějšího ZIPu s artefaktem vyjměte `JMHZ-Converter-Win11-x64.zip`. Porovnejte jeho SHA-256 s hodnotou z nezávisle zobrazeného logu sestavení. SHA-256 vnějšího ZIPu GitHubu a vnitřního distribučního ZIPu se liší.
3. Rozbalte celou složku do nové cesty s mezerami a českými znaky. Ponechte EXE společně s DLL a složkou `_internal`. V `build-report.json` ověřte očekávaný commit, Qt6/PySide6, x64, `build_host_role` a výsledek `copied_exe_self_test`. Standardní ZIP má stav `test_build_not_accepted`. Evidujte případné hlášení SmartScreen a podpis EXE ve vlastnostech souboru. Podnikové zásady spouštění aplikací použijte beze změny.
4. Porovnejte SHA-256 souboru `SHA256SUMS.txt` s nezávislou hodnotou z logu. Následující příkazy zkontrolují soubory a neočekávané položky. Spusťte je z rozbalené složky před vytvořením výstupů.

```powershell
$inventory = Get-Item -LiteralPath 'SHA256SUMS.txt'
(Get-FileHash -LiteralPath $inventory.FullName -Algorithm SHA256).Hash
$expected = @{}
foreach ($line in Get-Content -LiteralPath $inventory.FullName -Encoding UTF8) {
    if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw 'Neplatný inventář' }
    $hash, $name = $Matches[1], $Matches[2]
    if ($name -match '[\\:]' -or ($name.Split('/') | Where-Object { $_ -in '', '.', '..' }) -or
        $expected.ContainsKey($name) -or $name -eq $inventory.Name) { throw 'Neplatná cesta v inventáři' }
    $expected[$name] = $hash
}
$entries = @(Get-ChildItem -LiteralPath $inventory.DirectoryName -Recurse -Force)
if ($entries | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) { throw 'Neočekávaný odkaz' }
$actual = @($entries | Where-Object { -not $_.PSIsContainer -and $_.FullName -ne $inventory.FullName })
if ($actual.Count -ne $expected.Count -or $actual.Count -eq 0) { throw 'Počet souborů nesouhlasí' }
foreach ($file in $actual) {
    $relative = $file.FullName.Substring($inventory.DirectoryName.Length + 1).Replace('\', '/')
    if (-not $expected.ContainsKey($relative) -or
        (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne $expected[$relative]) {
        throw 'Obsah distribuce nesouhlasí'
    }
}
```

## 2. Běh a chráněný testovací kořen

Pod JmhzTester zavřete aplikaci. Skript nastavuje DACL v celém zadaném stromu. Předejte mu nový, lokální testovací kořen určený pro tento účel. Očekávejte návratový kód 0, `data: synthetic_only`, `status: passed`, `frozen: true`, `qt_binding: PySide6` a `final_export: blocked`. Použijte nové cesty pro report i demo.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'JMHZ-Přejímka-14'
$package = (Get-Location).Path
& (Join-Path $package 'configure-data-acl.ps1') -DataRoot $root
$exe = Join-Path $package 'JMHZ-Converter-Win11-x64.exe'
$p = Start-Process -FilePath $exe -WorkingDirectory $env:WINDIR -ArgumentList ('--self-test --report "{0}"' -f (Join-Path $root 'self-test.json')) -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Self-test failed: $($p.ExitCode)" }
Get-Content -LiteralPath (Join-Path $root 'self-test.json') -Encoding UTF8
Start-Process -FilePath $exe -WorkingDirectory $env:WINDIR -ArgumentList ('--demo --demo-directory "{0}"' -f (Join-Path $root 'source'))
```

Ověřte češtinu, dostupnost tlačítek při 1024×720 a DPI 100/125/150 %, zástupce s jinou pracovní složkou a korektní zavření bez otevřeného SQLite souboru. Druhý pokus se stejnou cestou reportu musí vrátit 2 a zachovat hash.

## 3. Import, XML a protokoly

| Krok | Akce a očekávaný výsledek |
| --- | --- |
| Kontext | Ukázka zobrazí TEST Organizace A a B. Pro září 2026 má A tři PP se součtem 300 a B dva PP se součtem 200. Stejné interní číslo PP v obou organizacích je izolované. Změna organizace nebo období vyčistí náhled. |
| Import | V B pro `2026-09` nastavte společný profil `2026-numbered.json`, importujte `b-2026-09-pp.csv` jako Windows-1250 se středníkem a spusťte **Kontrola a výpočty**. Čísla PP se zobrazí s počátečními nulami, počet je 2, součet 200 a dřívější import zůstane v historii. V A načtěte `a-2026-09-errors.csv` a ověřte nálezy a chybějící hodnotu bez náhrady nulou. |
| Obě schémata | V B vygenerujte přes **Celý měsíční paket…** XML po výběru `2026-employee.json`, `2026-monthly.json`, `b-2026-09-employer.csv`, `b-2026-09-parameters.json`. Musí projít místní XSD pro souhrn, PVPOJ a PP. Pro `2027-09` použijte odpovídající profil a soubory 2027, zopakujte úspěšnou validaci. Uložte pracovní XML do kořene ukázky nabídkou aplikace. |
| DIS | V B pro `2026-09` si poznamenejte vybraný import a identitu XML v **Historie kontrol / XML…**. V **Protokoly ČSSZ…** zvolte tento draft, zadejte referenci `TEST-B-DIS-1`, potvrďte kontext a načtěte `synthetic-data/protocols/test-b-2026-09-dis.xml`. Zobrazí se přijetí **do dalšího zpracování**. Uložte originál protokolu do chráněného kořene a porovnejte hash se vstupem. Stejné bajty a stejný kontext zachovají jeden záznam. |
| cJMHZ | Ke stejnému importu a XML přidejte `test-b-2026-09-cjmhz.xml`. Protokol zobrazí částečné přijetí a nález `TEST-1` s konkrétním PP. Při výběru u B `2027-09` se musí import odmítnout pro odlišné období. Pokud existuje druhý pracovní draft z téhož importu, ověřte odmítnutí duplicity. |
| Ruční oprava | V B `2026-09` otevřete **Chyby a opravy…**, vyberte původní nález `TEST-1`, doplňte syntetický popis a přes **Zapsat připravenou opravu…** vyberte správný pracovní import a XML v témže měsíci. Pro tento scénář stačí stejný draft. Tlačítko **Zaznamenat externí odeslání…** slouží evidenci skutečného externího kroku a v této přejímce se nepoužívá. |
| Další odpověď | K XML z opravy načtěte `test-b-2026-09-followup.xml`. V opravě zvolte **Navázat již načtenou odpověď…**, ručně potvrďte syntetickou vazbu s popisem. Stav původního nálezu je k přezkumu. Výslovně uzavřete `TEST-1` přes **Uzavřít po přezkumu…**. Historie uchová důvod a `TEST-OTHER` zůstane samostatně. |

## 4. Záloha, obnova a oprávnění

1. Pro B vytvořte **Nešifrovaná záloha…** do nového ZIPu v testovacím kořeni. Uložte SHA-256 mimo ZIP do testovacího záznamu. Pokus o druhé uložení přes stejnou cestu musí zachovat původní soubor. Před obnovou si poznamenejte počty importů, XML, protokolů a nálezů a SHA-256 vybraného originálu.
2. Pro obnovu spusťte EXE běžně ve stejném čistém profilu po zavření dema. Připravte chráněný výchozí kořen Qt v tomto profilu před obnovou. Na běžném čistém Windows je `%APPDATA%\JMHZ Converter\workspace`. Ověřte skutečnou cestu v systému. V demo režimu se B už nachází v registru a slouží pro negativní kontrolu duplicity.
3. V prázdném výchozím prostoru zvolte **Obnovit novou organizaci…**. Chybný pin má zanechat prázdný registr. Správný pin obnoví právě B a zachová importy, pracovní XML, SHA-256 originálu a uzavření `TEST-1`. Zopakujte otevření po restartu. Znovu použijte stejnou zálohu a potvrďte odmítnutí duplicity. Poškoďte pouze kopii testovacího ZIPu a ověřte odmítnutí při původním pinu.
4. Pod JmhzTester použijte `configure-data-acl.ps1 -DataRoot <kořen> -VerifyOnly` na zdrojový i cílový strom. Kořen má DACL účtu aplikace a SYSTEM. Podřízené položky mohou mít také bezpečnou nativní DACL CPythonu pro SYSTEM, Administrators a vlastníka. Zahrňte registr, organizační DB, pracovní XML, export protokolu, ZIP a obnovenou DB. Když jsou při zápisu přítomny `-journal`, `-wal` nebo `-shm`, zkontrolujte i jejich DACL. Běžné ukončení zálohy nebo obnovy má odstranit pracovní adresáře `.backup-*` a `.restore-*`.
5. Pod standardním účtem JmhzProbe zkuste otevřít výše uvedené cesty. Vyžadujte skutečné zamítnutí. Pro kontrolu předem ověřte, že JmhzProbe může otevřít kontrolní syntetický soubor určený oběma účtům mimo datový strom. Přístup správce obnovujícího vlastnictví nepatří do této zkoušky.
6. Zkontrolujte `%TEMP%`, dočasné adresáře aplikace, konzolové výstupy a systémové záznamy po běžném i neúspěšném běhu. Vyhledávejte umělý identifikátor či testovací popis bez kopírování obsahu do protokolu. Zaznamenejte také konfiguraci crash dumpů a stránkovacího souboru.

## 5. Záznam přejímky

Uveďte tester/datum, OS a konfiguraci, commit, SHA-256 ZIPu a inventáře, návratový kód, verze Qt/Pythonu z reportu, přístup druhým účtem, výsledky kroků 1–4 a odkazy na redigovanou evidenci. Citlivé soubory do evidence nevkládejte. Každý neúspěšný bod označte a zaznamenejte skutečný projev. Po úspěchu je doložen funkční běh konkrétního kandidáta na čisté stanici. Produkční schválení má vlastní podmínky v předprodukčním auditu.
