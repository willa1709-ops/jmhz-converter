# JMHZ: odesílání datovou schránkou – pracovní implementace

Rozšíření aplikace o odeslání již hotového XML prostřednictvím ISDS,
nezávisle na tom, odkud XML vzniklo. CSV ani Pascal/DOS se nemění.

## Implementováno

- Volba „Datová schránka – odeslání…“ pro vybranou organizaci, import a XML.
- Kontrola připravenosti podání, VS, měsíce, roku a SHA-256 XML.
- SOAP CreateMessage s jedinou XML přílohou pro schránku ČSSZ iie254d.
- Výslovné potvrzení uživatelem; heslo se neukládá.
- HTTPS/TLS, pevné domény testovacího a produkčního ISDS, bez přesměrování.
- Záznam pokusu ještě před síťovým voláním a historie výsledků v databázi organizace.
- Neurčitý výsledek po timeoutu nesmí vyvolat automatické opakování.
- Při jednoznačném úspěchu uložíme dmID, nikoli údaj o přijetí JMHZ.
- Příjem protokolů a evidence oprav používají stávající funkce.

## Aktuální blokace

Pracovní XML Converteru má submission_ready=false. Dialog proto nedovolí
skutečné odeslání, dokud nebude finální XML metodicky a technicky schváleno.
To není překážka implementace odesílacího modulu.

## Co ověřit před ostrým provozem

- Porovnat skutečný SOAP request se současným oficiálním WSDL/ISDS testovacím prostředím.
- Ověřit přihlašování, oprávnění a identitu odesílající schránky.
- Provést integrační test bez skutečných mzdových údajů a Windows 11 přejímku.
- Připravit postup při chybě autorizace, nejednoznačné odpovědi a doručence.
- Doložit schválenou metodickou úplnost konkrétního finálního JMHZ.

## Omezení

Jeden XML soubor do 18 MiB; pouze přihlášení jménem a heslem.
Bez automatického vyzvednutí zpráv, bez ověřování podpisů a bez certifikátů.
Nemáme ještě samostatné ověření datové schránky skutečně přihlášeného uživatele.
Přístupové údaje neukládat. Záznamy v organizační SQLite nejsou šifrované.

## Zdroje

- ČSSZ: https://www.cssz.gov.cz/identifikatory-datovych-schranek-pro-podani-jmhz
- ISDS: https://datovka.gov.cz/info/cs/2037.html
- Projekt: schválená pravidla v2.9; nově dohodnuté odesílání.
