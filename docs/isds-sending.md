# JMHZ: odesílání datovou schránkou – pracovní implementace

Rozšíření aplikace o odeslání již hotového XML prostřednictvím ISDS,
nezávisle na tom, odkud XML vzniklo. CSV ani Pascal/DOS se nemění.

## Implementováno

- Volba „Datová schránka – odeslání…“ pro vybranou organizaci, import a XML.
- Kontrola připravenosti podání, VS, měsíce, roku a SHA-256 XML.
- SOAP CreateMessage s jedinou XML přílohou pro schránku ČSSZ iie254d.
- Před vytvořením zprávy se v ISDS ověří ID schránky a oprávnění účtu
  odesílat. Pokud ID v evidenci organizace chybí, lze ho zadat v dialogu.
  V takovém případě musí ISDS potvrdit i shodu IČO držitele s organizací.
- Výslovné potvrzení uživatelem; heslo se neukládá.
- HTTPS/TLS, pevné domény testovacího a produkčního ISDS, bez přesměrování.
  Testovací provoz používá `ws1.czebox.cz`, produkční
  `ws1.mojedatovaschranka.cz`.
- Záznam pokusu před voláním CreateMessage. Dialog zobrazuje historii
  období z databáze organizace včetně otisků XML a dostupných dmID.
- Po pokusu o CreateMessage je stejný otisk XML v organizaci blokovaný
  i při výběru jiného importu. Po timeoutu nebo přerušení programu
  zkontrolujte odeslané zprávy přímo v ISDS.
- Při jednoznačném úspěchu uložíme dmID, nikoli údaj o přijetí JMHZ.
- Příjem protokolů a evidence oprav používají stávající funkce.

## Aktuální blokace

Pracovní XML Converteru má submission_ready=false. Dialog proto nedovolí
skutečné odeslání, dokud nebude finální XML metodicky a technicky schváleno.
To není překážka implementace odesílacího modulu.

## Přejímka před ostrým provozem

- Porovnat skutečný SOAP request se současným oficiálním WSDL/ISDS testovacím prostředím.
- V testovacím ISDS ověřit přihlašování, oprávnění a identitu odesílající
  schránky pomocí účtu a příjemce určených pro test.
- Provést integrační test bez skutečných mzdových údajů a Windows 11 přejímku.
- Připravit postup při chybě autorizace, nejednoznačné odpovědi a doručence.
- Doložit schválenou metodickou úplnost konkrétního finálního JMHZ.

## Omezení

Jeden XML soubor do 18 MiB; pouze přihlášení jménem a heslem.
Bez automatického vyzvednutí zpráv, bez ověřování podpisů a bez certifikátů.
Dialog používá produkční ISDS. Automatické testy nahrazují síťovou
komunikaci syntetickými odpověďmi.
Přístupové údaje neukládat. Záznamy v organizační SQLite nejsou šifrované.

## Zdroje

- ČSSZ: https://www.cssz.gov.cz/identifikatory-datovych-schranek-pro-podani-jmhz
- ISDS: https://datovka.gov.cz/info/cs/2037.html
- Referenční implementace SOAP operací a příznaku oprávnění: https://deb.debian.org/debian/pool/main/libi/libisds/
- Projekt: schválená pravidla v2.9; nově dohodnuté odesílání.
