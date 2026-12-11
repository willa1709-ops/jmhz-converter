# Šifrované úložiště JMHZ Converteru

Technický kandidát pro Windows 11 x64. Produkční používání zůstává **NO-GO**. Přejímku provádějte se syntetickými daty. Uložení pracovního XML ani jeho externí kopie neaktivuje finální podání. [Předprodukční audit](preproduction-pr14.md)

## První spuštění a migrace

1. Zavřete všechny instance Converteru včetně předchozích sestav. Ověřte aktuální zálohu a dostatek místa na lokálním svazku s BitLockerem. Datový prostor a výstupy patří do místního profilu standardního účtu. Odmítají se odkazy, junctiony a UNC cesty v chráněném úložišti.
2. Spusťte Windows 11 EXE běžně. Pokud je přítomný starý registr, rozhraní nabídne výslovný převod. Jako cíl obnovovacího souboru `.jmhzkey` vyberte nový soubor mimo datový prostor. Zvolte samostatné, náhodně generované heslo dlouhé alespoň 16 znaků. Udržujte heslo v odděleném správci hesel a obnovovací soubor v zálohovaném odděleném umístění. Aplikace požádá o opakování hesla a zapíše pouze jeho šifrovaný výsledek.
3. Převod zamkne registry a databáze původní generace pro zápis. SQLCipher vytvoří v chráněném pracovním adresáři nové šifrované databáze. Kontrola zahrne strukturu SQLite, referenční integritu, vlastníka, hashe XML a originálů protokolů, schéma, všechna logická data a údaje `application_id` a `user_version`. Porovnávají se explicitně uložené identifikátory a hodnoty, včetně BLOB a `sqlite_sequence`. Implicitní SQLite rowid není identita aplikace. Neznámá organizační DB mimo registr blokuje převod.
4. Po ověření a zápisu místního klíče i obnovovacího souboru se nová generace zveřejní jedním přejmenováním na stejném svazku. Aplikace následně otevírá registr a organizační DB v adresáři `encrypted-v1`. Zahrnuje historii, profily, plány, originály odpovědí a opravy. Windows verze převádí také existující `config.sqlite3` a `definitions.sqlite3` z datové složky aplikace.

Původní databáze se zachovávají v původním stavu pro ověření a řízený návrat. Stále jsou čitelné na úrovni souborů. Dokud je správce nevypořádá, držte je na chráněném šifrovaném svazku a nepoužívejte starší binárku. Aktuální aplikace odmítne otevřít původní prostor jako obyčejnou databázi, pokud existuje nová generace. Hodnoty historických pracovních XML se převedou z DB. Dříve ručně uložené plaintext exporty, staré ZIP zálohy i případné další duplicitní soubory musejí projít provozní inventurou podle pravidel retence.

### Po přerušení

- Pokud `encrypted-v1` nevznikl, původní registr zůstává referencí. Znovu ověřte jeho dostupnost ve stávající chráněné kopii a spusťte převod s novým cílem pro obnovovací soubor. Při tvrdém ukončení může zůstat `.encrypted-*`. Staging obsahuje šifrované kopie. Prověřte, že žádná migrace neběží, než zbylou složku správcovsky vypořádáte.
- Pokud `encrypted-v1` existuje, nejprve ověřte jeho integritu a dostupnost klíče. Neotevírejte starší generaci pro zápis jen proto, že místní DPAPI klíč chybí.
- Návrat ke starému formátu proveďte pouze v řízené údržbě a tak, aby se neztratily žádné změny z nové generace. Před prvním novým zápisem lze oddělit novou generaci a ponechat původní jako autoritativní. Po nových zápisech nejprve vytvořte a ověřte šifrovanou zálohu. Návrat musí zahrnout její nové záznamy. Aplikace sama starou DB nepřepisuje ani nemaže.

## Záloha, ztráta klíče a další stanice

| Situace | Postup |
| --- | --- |
| Přenos jedné organizace nebo obnova po havárii | Vytvořte `Šifrovaná záloha…` do nového souboru `.jmhzbak`. Zadejte samostatné silné heslo a uložte zobrazený SHA-256 jinou cestou. Na nové stanici vytvořte její vlastní šifrované úložiště. Přes `Obnovit novou organizaci…` vyberte archiv, SHA-256 a heslo. Obnova zkontroluje autentizační tag, obsah a vazby, přenese definice a znovu zašifruje organizační DB klíčem cíle. Existující organizace se nepřepisuje. |
| Místní DPAPI klíč chybí nebo je registr přenesený do jiného profilu | Pokud máte úplnou šifrovanou generaci, při běžném spuštění zvolte obnovu klíče a použijte její `.jmhzkey` s heslem. Aplikace potvrdí klíč na registru před nahrazením místního obalu. Obnova předchozího absolutního umístění pasivních definic vyžaduje tytéž soubory se stejnými hashy. Pro běžný přenos organizací použijte přenosné zálohy, které cesty definic přepíšou. |
| Ztráta místního DPAPI klíče a obnovovací fráze | Obnovte z nezávislé `.jmhzbak` a jejího hesla. Bez dostupné odemykací metody šifrovaný obsah nelze obnovit. Před použitím ověřte obě cesty obnovy a pravidelně zkoušejte obnovu na odlišném účtu nebo stroji. |

Organizační záloha zachová mzdová data, pracovní XML, odpovědi a opravy dané organizace. Samostatná aplikace a její pomocné konfigurační databáze se přenášejí jako uzavřená šifrovaná generace s vlastní obnovovací obálkou. Zjištěný nebo ztracený obnovovací soubor řešte jako bezpečnostní incident. Revokace a rotace hlavního klíče vyžaduje ověřený převod do nového prostoru, včetně vypořádání všech starých obálek a záloh.

## Pracovní XML a provozní ochrana

Pracovní XML zůstává v SQLCipher až do výslovného potvrzení **Externí kopie pracovního XML…**. Qt vytvoří čitelný soubor v nové složce pod místním `JMHZ-exports`, chráněné oprávněními účtu. Stejná politika platí pro čitelné kopie originálů protokolů a PDF. Aplikace nic sama neodesílá. Před převzetím další aplikací nebo přenosem vytvořené kopie ověřte oprávnění a způsob následné likvidace pod schválenou retencí. Externí soubor je záměrně čitelný a nešifruje další kopie, které vytvoří příjemce.

Paměť procesu během práce obsahuje odemčená data. Používejte BitLocker, běžný standardní účet, omezené crash dumpy a přístup ke stránkovacímu souboru. Vymezte sdílenou diagnostiku na chybové kódy a redigované výstupy. Identifikátory, diagnostické zprávy protokolů, zdrojová data a mzdové hodnoty patří do soukromého UI a šifrované DB. Přesouvání do adresáře s dědičnými právy jiných uživatelů musí zohlednit ochranu exportů, schránku a systémové kopie.

## Bezpečnostní rozbor

- **SQLCipher.** Připnutý `sqlcipher3` poskytuje SQLCipher 4 s nativním šifrováním a autentizací stránek. HKDF-SHA-256 odvozuje odlišené 256bitové klíče registru, každé organizace a pomocných databází. Běžné připojení v chráněném režimu vyžaduje funkční SQLCipher a správný klíč. Žurnály přebírají ochranu stránek, dočasná SQLite tabulková data jsou v paměti. Hash původních dat, kontrola integrity SQLite a HMAC stránek mají odlišný účel. Ochrana nedokládá časovou čerstvost celého dřívějšího snímku. [SQLCipher](https://www.zetetic.net/sqlcipher/design/)
- **Místní klíč.** 256bitový hlavní klíč pochází z CSPRNG operačního systému. `CryptProtectData` používá uživatelský režim DPAPI s vypnutou interakcí. Místní soubor ukládá jen obálku. Hesla a klíče se nepředávají v argumentech aplikace ani v jejích výstupech. Tato ochrana je pro oddělení účtů a při získání kopie disku. Proces běžící pod stejným uživatelem nebo kompromitovaný systém má širší možnosti. [Windows DPAPI](https://learn.microsoft.com/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
- **Přenosná obálka.** `cryptography` používá Scrypt s náhodnou 16bajtovou solí a parametry N=131072, r=8, p=1. AES-256-GCM má náhodný 12bajtový nonce a autentizuje hlavičku formátu. Obnovovací soubor a archiv používají rozdílné značky formátu. Klíč pro SQLCipher snapshot je oddělen kontextem HKDF od klíče obálky. Neověřený archiv se nerozbaluje. Horní limit šifrovaného ZIPu je 128 MiB a dešifrovaná ZIP vrstva zůstává v paměti. Na disk se při obnově ukládají jen šifrovaná DB a pasivní schválené definice. Silné heslo je nutné kvůli offline pokusům nad kopií obálky. [Cryptography](https://cryptography.io/)
- **NTFS.** Nové soukromé adresáře používají Windows implementaci `mkdir(0700)` v dodaném CPythonu. CI ověřuje NTFS DACL a na vyhrazeném dočasném stroji pod druhým standardním účtem zkouší načtení syntetické databáze, čitelného exportu i DPAPI obálky prvního účtu. Závěrečný self-test z kopie zabaleného EXE provede šifrovanou migraci, vytvoří zálohu, obnoví ji s jiným hlavním klíčem a ověří odpovědi i opravy. Cílová stanice potřebuje vlastní přejímku.
- **Nativní závislosti.** Nová sestava `sqlcipher3 0.6.5+jmhz1` používá SQLCipher 4.21.0 a staticky linkovaný OpenSSL 3.5.10 LTS. Původ, hashe, rozsah nativních CVE a podmínky provozního vypořádání starých souborů uvádí závěrečný audit. [Bezpečnostní audit PR #15](security-audit-pr15.md)
- **Hranice formátu.** Schválené offline balíčky schémat jsou pasivní metodické podklady. Neukládejte do nich mzdy ani osobní údaje. Ručně importované dokumenty v databázi doplňkových nástrojů jsou šifrované. Zdrojový CSV/XLSX a ručně vybrané původní soubory zůstávají pod správou uživatele mimo aplikaci. Starší Win7 a vývojová cesta na Linuxu slouží syntetickým scénářům se zřetelně označeným starým formátem.

Výsledky CI, verze sestavy a odkazy na artefakty jsou uvedené v pull requestu.
