"""Shared System-1 driver. Perception, grants and effects stay with surface adapters.

A remembered step is explicit replay, not calibrated generalisation: LAYA repeats it alone only for the same goal, the
same inputs and the same page, and only when the step is harmless. Anything else is handed up. Only independently
checked effects are learned. No driver callback is executable content from a page or model.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import unquote, urljoin, urlsplit
import uuid

GATE = .95
LESSON_S = 900  # a goal begun longer ago is no longer what the chat is working on
# What the adapters write when nobody gave a goal. No later goal can ask for these steps, so nothing is remembered.
_NO_GOAL = re.compile(r'\s*|Agent browser actions|Agent computer-use in .*')
NOT_READ = 'This page was not read in full, so LAYA cannot tell it from a similar one'
FRAME_UNREAD = 'A part of this page comes from another site and could not be read, so LAYA cannot tell this page from a similar one'
NOT_NAMED = 'LAYA does not repeat steps here yet, because it is not told which page or window is open'
SWITCH_UNREAD = 'It could not be read whether a checkbox or switch on this page is on, so LAYA cannot tell this page from a similar one'
FIELD_DIFFERS = 'A field on this page holds something else than this task gives, so this is not the page LAYA knows'
NOT_ASKED = 'LAYA has not seen this step on this page, and its model could not be asked'
NOT_HARMLESS = 'LAYA does not know this step to be harmless, so it is for the agent or the person'
NOT_ONE_CONTROL = 'Not exactly one control on this page fits the step'
PROOF_TELLS = 'What showed that the step worked is text of the page, and LAYA keeps no text of a page'
# LAYA's own words for a step that is handed up: no typed text is in them, so they stay as they are in the records.
_REASONS = {'', NOT_READ, FRAME_UNREAD, NOT_NAMED, SWITCH_UNREAD, FIELD_DIFFERS, NOT_HARMLESS, 'private', 'owner-wall', 'grant-or-target-refused', 'postcheck-failed'}

# Steps that spend, send, publish, delete, sign or cannot be taken back belong to the person. Word beginnings, without
# accents. The list can never be complete, so it is only half of the rule: what LAYA clicks must also be on _HARMLESS.
_PERSON = re.compile(r'\b(?:' + '|'.join((
    # English
    r'pay|purchas|buy|check ?out|order|subscri|unsubscri|donat|tip\b|bid\b|rent\b|book\b|reserv|transfer|withdraw|deposit'
    r'|invest|trad(?:e|ing)\b|sell\b|send|submit|post\b|publish|public\b|publicly|shar(?:e|ing)\b|repl(?:y|ies)\b|respond'
    r'|forward\b|invit|upload|download|export|import\b|delet|remov|eras|wip(?:e|ing)\b|destroy|discard|trash|purg|clear'
    r'|reset|revert|restor|overwrit|replac|renam|install|uninstall|updat|upgrad|downgrad|cancel|clos(?:e|ing)\b|terminat'
    r'|deactivat|disabl|enabl|activat|suspend|revok|block|ban\b|mute\b|leave\b|follow\b|unfollow|join\b|accept|agree'
    r'|approv|authori[sz]|allow|grant|confirm|consent|reject|declin|refus|sign\b|sign(?:in|up|out|off)\b|log ?(?:in|out|off|on)\b'
    r'|regist|enrol|creat|add\b|sav(?:e|ing)\b|apply (?:now|for)|merg|deploy|release\b|roll ?back|execut|run\b|stop\b'
    r'|shut ?down|restart|reboot|power off|factory|encrypt|lock\b|unlock|archiv|move\b|print\b|vot(?:e|ing)\b|claim|redeem'
    r'|call\b|dial\b|report (?:abuse|user|spam|post|comment|problem)|open (?:an?|new|account|position|ticket|dispute|case|issue)\b'
    r'|yes\b|ok(?:ay)?\b|proceed|continu|finish|passw|passcode|passphrase|pin\b|otp\b|security code|cvc|cvv|card number|iban\b|ssn\b|secret|api key|token|credential'
    r'|recovery|seed phrase|private key',
    # Also said by addresses: a link to /sale/7/refund acts as soon as it is opened
    r'refund|charg(?:e|ing)\b|mark\b|make (?:an? )?(?:admin|owner)|promot|demot|assign|toggle|kill|drop\b|quit\b|exit\b|opt ?(?:in|out)\b'
    r'|un(?:publish|friend|send|link|assign)|end (?:session|call|meeting)|swap|stak(?:e|ing)\b|mint\b|ship\b|fulfil|hire\b|fire\b|kick\b'
    r'|flag\b|(?:un)?like\b|(?:up|down)vote|repost|retweet|spam\b|rembours|marquer|reembols|marcar\b|rimbors|erstatt|markier|terugbetal|markeer',
    # Two words in one spelling: "resume" is a French summary, and in English it bills a subscription again; "regle" is a
    # ruler, and with other accents it means paid; "ordenar" sorts, and in Latin America it places an order
    r'resume\b|regle\b|ordenar\b(?! por\b)',
    # "Open" and its translations are harmless for a page, not for a door or a program
    r'door|gate\b|garage|valve|shutters?\b|volets?\b(?! lateral)|porte\b|portail|puerta|porta\b|tur\b|tor\b|deur\b|setup\b|exe\b|msi\b|dmg\b|pkg\b|bat\b|ps1\b',
    # French
    r'achet|achat|acquer|command|regl(?:er|ement)|virement|virer|envoy|envoi|expedi|transmet|publi|poster\b|partag|repond'
    r'|supprim|effac|retir|enlev|vider?\b|corbeille|detrui|ecras|remplac|annul|resili|clotur|ferm(?:er|eture)|desactiv'
    r'|activ(?:er|ation)|abonn|desabonn|inscri|desinscri|quitt|bloqu|rejet|approuv|autoris|valid|connect|connexion|deconne'
    r'|mot de passe|mdp\b|identifiant|enregistr|sauvegard|ajout|cre(?:er|ation)\b|souscri|reinitialis|restaur|telecharg'
    r'|depos|soumet|soumis|postul|vend(?:re|s)\b|mettre (?:en ligne|a jour)|redemarr|eteindre|arret|imprim|deplac|appel|signer\b'
    r'|ouvrir une?\b|modif|oui\b|terminer',
    # Spanish, Portuguese, Italian
    r'compr|acquist|pag(?:ar|are|o|os|a|ue|ament[oi])\b|envi(?:ar?|e|o)\b|invi(?:a|are|o)\b|elimin|borr|suprim|quitar|vaciar|exclu|apag'
    r'|rimuov|svuot|conferm|acept|aceit|accett|rechaz|recus|rifiut|autoriz|suscri|abbon|disdi|baja\b|cerrar|encerr|fechar|chiud'
    r'|inici[ao]r? ses|sesion|contrasen|clave\b|senha|compart|partilh|condivid|pubblic|trasfer|bonific|registr|guardar?\b|salv'
    r'|crear?\b|criar|anad|agreg|adicion|aggiung|firmar?\b|assina|descart|reemplaz|sostitu|substitu|don(?:ar|are|a)\b|doar|doac'
    r'|descarg|baix|scaric|caric|subir\b|reinici|restablec|ripristin|pedi(?:r|do)\b|realizar|finaliz|desativ|disattiv|attiv|ativ|entrar\b'
    r'|sair\b|acced|esci\b|iscriv|inscrev|prenot|ordina\b|instal|sim\b|si\b|abrir una?\b|abrir uma?\b|abrir (?:cuenta|conta)|aprir?e? (?:una?|conto)',
    # German, Dutch
    r'kauf|verkauf|einkauf|bestell|bezahl|zahl(?:en|ung)|uberweis|kasse|ja\b|absend|verschick|schick|veroffentlich|teilen|antwort'
    r'|losch|loesch|entfern|verwerf|leeren|papierkorb|abbrech|kundig|kuendig|abmeld|anmeld|einlogg|auslogg|bestatig|bestaetig'
    r'|annehm|akzept|zustimm|ablehn|genehmig|erlaub|freigeb|schliess|eroffn|kennwort|speicher|erstell|hinzufug|ersetz|zuruckset'
    r'|uberschreib|buch(?:en|ung)\b|spend|unterschr|unterzeichn|hochlad|herunterlad|aktivier|deaktivier|sperr|verlass|beitret'
    r'|stornier|widerruf|kopen|koop|betal|verzend|verstuur|stuur|verwijder|wissen\b|annuleer|bevestig|weiger|opzeg|afmeld'
    r'|aanmeld|inlog|uitlog|wachtwoord|opslaan|toevoeg|delen\b|plaats|overmak|overboek|sluit|uitschrijv|inschrijv|akkoord|vervang',
    # Buying, sending, deleting and confirming in Scandinavian, Finnish, Polish, Czech, Hungarian, Romanian, Turkish,
    # Indonesian and Vietnamese. A name in a script LAYA cannot read is handed up whatever it says (see _words).
    r'kop\b|kjop|kj\u00f8p|k\u00f8b|skick|slett?|ta bort|radera|fjern|bekraft|bekreft|osta\b|maksa|laheta|poista|vahvista'
    r'|kup|zap[l\u0142]ac|p[l\u0142]ac|p[l\u0142]atnosc|wys[l\u0142]|usun|potwierdz|koup|zaplat|odesl|smaz|odstran|potvrd|objedn'
    r'|vasarl|fizet|kuld|torl|torol|megeros|cumpar|plat(?:a|este|iti)\b|trimi|sterg|sat[i\u0131]n al|ode(?:me|yin)?\b|gonder'
    r'|sil\b|onayla|beli\b|bayar|kirim|hapus|konfirmasi|mua\b|thanh toan|gui\b|xoa\b|xac nhan',
)) + ')')
# Said by addresses only: a link acts as soon as it is opened, and "/rm/4" is no word of a label.
_ACTS = re.compile(r'\b(?:del|rm|set|start|pause|action|do|cmd)\b')

# What LAYA may click alone, whatever kind of control it is: a whole label that only opens, shows, finds, sorts or turns a
# page. "Open" is harmless for a menu and not for a position, a pull request or an account, so its object must be on these
# lists too. All languages are in one list, without accents, so a word stays out when it is something to do in any of them:
# "Home" arms an alarm or moves a machine, a "Hint" can cost one, "Retour" sends goods back in Dutch.
_PARTS = (  # these only fold away, so they may be hidden as well; a hidden photo or post is hidden from other people
    r'menu|side ?bar|tool ?bar|panel|details?|filters?|preview|legend|ruler|help|description'
    r'|volet lateral|panneau|barre (?:laterale|d outils)|filtres?|apercu|legende|aide'
    r'|painel|barra (?:lateral|laterale|de herramientas|de ferramentas|degli strumenti)|detalles?|detalhes?|filtros?|vista previa'
    r'|leyenda|legenda|ayuda|ajuda|descripcion|descricao|pannello|dettagli|filtri|anteprima|righello|aiuto|descrizione'
    r'|seitenleiste|symbolleiste|vorschau|lineal|hilfe|beschreibung|zijbalk|werkbalk|paneel|voorbeeld|liniaal|beschrijving')
_PLACES = (  # a name that says by itself where it leads
    r'settings|options|preferences|results?|overview|summary|info(?:rmation)?|history|documentation|docs|guide|examples?|instructions'
    r'|shortcuts|calendar|gallery|about|blog|news|faq'
    r'|parametres|reglages|resultats?|infos|informations|historique|exemples?|raccourcis|calendrier|galerie|accueil'
    r'|ajustes|configuracion|opciones|preferencias|resultados?|resumen|informacion|historial|documentacion|guia|ejemplos?|instrucciones'
    r'|calendario|galeria|configuracoes|definicoes|opcoes|resumo|informacoes|historico|documentacao|exemplos?|instrucoes'
    r'|impostazioni|opzioni|preferenze|risultat[io]|riepilogo|informazioni|cronologia|documentazione|guida|esempi|istruzioni|galleria'
    r'|einstellungen|optionen|ergebnisse?|ubersicht|zusammenfassung|informationen|verlauf|dokumentation|anleitung|beispiele?|kalender'
    r'|startseite|instellingen|opties|voorkeuren|resultaten|overzicht|samenvatting|informatie|geschiedenis|documentatie|handleiding')
_FILES = (
    r'columns?|rows?|files|folders?|colonnes?|fichiers|dossiers?|columnas?|colunas?|carpetas?|pastas?|colonne|cartell[ae]'
    r'|spalten|dateien|ordner|kolommen|bestanden|mappen')
_LISTS = (  # in English some of these are also things to do ("List" sells, "Page" calls somebody), so never without a verb
    r'page(?: \d+)?|pages|list|grid|table|chart|map|images?|photos?|liste|tableau|plan|paginas?(?: \d+)?|lista|tabla|tabela'
    r'|mapa|grafico|imagen(?:es)?|imagens?|fotos?|pagine|elenco|griglia|tabella|mappa|immagin[ei]'
    r'|seiten?(?: \d+)?|tabelle|diagramm|bilder|lijst|tabel|grafiek|afbeeldingen')
# "Show" can also mean to other people: alone, and for what can be hidden from them, such as a photo, a map, a calendar or
# the results of a poll.
_SHOW = r'show|afficher|mostrar|mostra|toon'
_NOT_POSTED = r'(?!calend|kalend|galer|galler|blog|news|about|hist|cronolog|verlauf|geschied|result|risultat|ergebnis)'
_VIEW = (r'view|see|preview|search|find|voir|rechercher|chercher|trouver|ver|visualizar|buscar|pesquisar|procurar|vedi|visualizza|cerca'
         r'|trova|bekijk|zoek')
_OPEN = r'open|read|browse|ouvrir|lire|consulter|abrir|leer|ler|apri|leggi|lees'  # not harmless alone: a door app says "Open" too
_HIDE = r'hide|masquer|cacher|ocultar|esconder|nascondi|verberg'
_SHOW_LAST = r'anzeigen|tonen|weergeven'  # German and Dutch put the verb last
_VIEW_LAST = r'ansehen|suchen|bekijken|zoeken'
_OPEN_LAST = r'offnen|lesen|openen|lezen'
_MORE = (r'all|more|less|next|previous|full|hidden|advanced|recent|tout|tous|toutes|plus|moins|todos?|todas?|tudo|mas|mais|menos'
         r'|tutti|tutte|tutto|piu|meno|alle|mehr|weniger|meer|minder')
_MORE_OR_LESS = r'more|less|plus|moins|mas|mais|menos|piu|meno|mehr|weniger|meer|minder'
_THE = r'the|this|search|le|la|les|l|ce|cette|de|d|des|du|el|los|las|o|a|os|as|del|do|da|il|lo|i|gli|di|dei|delle|der|die|das|den|het'
_SORT_KEY = (r'date|name|title|price|size|type|category|relevance|popularity|rating|newest|oldest|nom|titre|prix|taille|categorie|pertinence'
             r'|fecha|nombre|precio|tamano|tipo|relevancia|data|nome|preco|prezzo|datum|preis|grosse|naam|prijs|grootte')
_BY = rf'(?: (?:{_SORT_KEY}))'
_SORTS = (r'(?:sort|filter)(?:ed)?(?: by)?{0}|(?:trier|filtrer)(?: par)?{0}|tri par{0}|(?:ordenar por|filtrar(?: por)?){0}|filtra(?: per)?{0}'
          r'|(?:sorteren|filteren)(?: op)?{0}')
_SORTS_BY = _SORTS.format(_BY) + rf'|nach (?:{_SORT_KEY}) (?:sortieren|filtern)'
_SORTS = _SORTS.format(_BY + '?') + rf'|(?:nach (?:{_SORT_KEY}) )?(?:sortieren|filtern)|(?:sortieren|filtern) nach'
_SOME = rf'(?:(?:{_THE}|{_MORE}) ){{0,3}}'
# Says that it only changes what this person sees, so it may be a switch as well. Not "View files", "Show files" or a bare
# "Filter": as switches those are what a guest may see, and the filter that keeps bad sites out.
_OWN = '|'.join((
    _SORTS_BY,
    rf'(?:{_SHOW}) {_SOME}(?:{_PARTS})|show (?:the )?hidden (?:{_FILES})|(?:{_HIDE}) {_SOME}(?:{_PARTS})',
    rf'{_SOME}(?:{_PARTS}) (?:{_SHOW_LAST}|ausblenden|verbergen)'))
_HARMLESS = re.compile('|'.join((
    rf'{_OWN}|{_SORTS}|{_PARTS}|{_PLACES}|(?:page|pagina|seite) \d+',
    rf'(?:{_SHOW}) (?:{_MORE_OR_LESS})|(?:{_VIEW})(?: (?:{_MORE})){{0,2}}|(?:{_MORE_OR_LESS}) (?:{_SHOW_LAST})|(?:(?:{_MORE}) )?(?:{_VIEW_LAST})',
    rf'(?:{_SHOW}) {_SOME}{_NOT_POSTED}(?:{_PLACES}|{_FILES})|(?:{_VIEW}|{_OPEN}) {_SOME}(?:{_PARTS}|{_PLACES}|{_FILES}|{_LISTS})',
    rf'{_SOME}{_NOT_POSTED}(?:{_PLACES}|{_FILES}) (?:{_SHOW_LAST})|{_SOME}(?:{_PARTS}|{_PLACES}|{_FILES}|{_LISTS}) (?:{_VIEW_LAST}|{_OPEN_LAST})',
    r'(?:advanced|simple|list|grid|compact|full) view|affichage avance|zoom (?:in|out)|refresh|recherche|suche',
    r'(?:next|previous|prev|first|last)(?: (?:page|slide|step|month|week|day|year|image|results?))?|(?:go )?back',
    r'back to (?:the )?(?:top|home|menu|list|search|results|overview|previous page)|(?:load|learn|read) more|more(?: details| info| information)?',
    r'(?:expand|collapse)(?: all| details| section| row| menu)?|(?:deplier|replier)(?: tout)?|en savoir plus|lire la suite',
    r'(?:page )?(?:suivante?|precedente?)|retour (?:a l accueil|a la liste|aux resultats|a la page precedente)',
    r'(?:pagina )?(?:siguiente|anterior|seguinte|successiv[ao]|precedente)|proxim[ao](?: pagina)?|volver|voltar|atras|indietro',
    r'(?:nachste|vorherige)(?: seite)?|zuruck|(?:volgende|vorige)(?: pagina)?|terug',
)))
_OWN_VIEW = re.compile(_OWN)
# A list that only sorts or filters. Many others save the choice at once ("Role", "Who can see this"), and "Filter" alone can
# be the one that keeps bad sites out.
_CHOOSES = re.compile(rf'(?!(?:filter(?:ed|n|en)?|filtr(?:er|ar?))$)(?:{_SORTS})')
# A sign outside these says something _words drops: an amount, a picture of a bin, "&" and a second action.
_PLAIN = re.compile(r"[\w\s'\u2019.:\u2026<>|\u2039\u203a\u00ab\u00bb\u2190-\u2193\u25b2-\u25c5\u2010-\u2015-]+")
# Words that tell nobody anything about the person who typed them. All others count, also a name of two letters.
_COMMON = re.compile('|'.join((
    _PARTS, _PLACES, _FILES, _LISTS, _SHOW, _VIEW, _OPEN, _HIDE, _SHOW_LAST, _VIEW_LAST, _OPEN_LAST, _MORE, _THE, _SORT_KEY,
    r'shown|found|loaded|loading|done|ready|step|first|last|back|top|sort|sorted|filter|filtered|expand|collapse|refresh|zoom',
    r'an?|and|or|but|not|no|of|to|in|on|at|by|for|from|with|is|are|was|were|be|been|have|has|had|it|its|i|you|your|he|she|we|they|my|our|that|there'
    r'|true|false|am|as|so|if|then|when|what|which|who|how|can|do|does|did|after|before|only|also|still|just|same|each|every|one|own|off|up|out|over|under',
    r'au|aux|avec|ce|dans|en|est|et|il|elle|je|mon|ne|nous|on|ou|par|pas|pour|que|qui|sa|son|sont|sur|un|une|vos|votre|vous',
    r'al|como|con|em|es|esta|na|nos?|para|por|se|seu|si|su|sus|tu|um|uma|una|unos|y|che|della|e|non|nella|per|sono|suo|tra',
    r'auf|aus|bei|dem|ein|eine|einen|fur|ich|ihre?|im|ist|mit|nach|nicht|oder|sie|sind|und|von|wir|zu|zum|zur|een|en|je|met|niet|om|uw|van|voor|zijn')))
_COUNTED = re.compile(  # "Page 2 of 14", "Seite 2/14", "12 results"
    r'\b(?:page|pagina|seite|step)\s*(?:\d{1,3}\b(?![.,]\d)\s*)?(?:(?:/|(?:of|sur|de|di|von|van)\b)\s*\d{1,3}\b(?![.,]\d))?'
    rf'|(?<![\d.,])\b\d{{1,3}}\s+(?:{_FILES}|pages?|paginas?|pagine|seiten?|results?|resultats?|resultados?|risultat[io]|ergebnisse?|resultaten|images?|photos?)\b')
_UNSPACED = r'[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]'  # Thai, Japanese, Chinese ...: no spaces between words
# The whole name of a search box: "Findings" and "Suchtberatung" only begin like one, and "Search description" is saved.
_SEARCH = re.compile(r'(?:search|find|rechercher?|chercher|buscar?|pesquisar?|cerca|suchen?|zoeken?)\b')
_SHOWN = ('name', 'label', 'text', 'title', 'ariaLabel')
_NAMES = _SHOWN + ('placeholder', 'inputName', 'automationId')
# Only for these does a bare name such as "Calendar" say what opens. On a switch or in a list it says what is turned on.
_LEADS = {'button', 'link', 'hyperlink', 'tab', 'tabitem', 'menuitem', 'treeitem'}
_WRITING = {'textbox', 'searchbox', 'edit', 'document'}  # free text: what it holds is not a command
_SWITCHES = {'checkbox', 'radio', 'radiobutton', 'switch', 'menuitemcheckbox', 'menuitemradio'}
_ENTERS = {'fill', 'type_text', 'set_value'}
_HIDDEN = re.compile(r'\(\d+ characters\)')  # what the records keep instead of a typed text
_FIXED = {'role', 'className', 'path', 'exists'}  # said by the program about a control or a proof, never by a person


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _bind(value, inputs):
    if isinstance(value, dict):
        return {k: _bind(v, inputs) for k, v in value.items()}
    if isinstance(value, list):
        return [_bind(v, inputs) for v in value]
    matches = [k for k, v in inputs.items() if str(v) == str(value) and value is not None]
    if len(matches) == 1:
        return {'$input': matches[0]}
    return _goal(value, inputs) if isinstance(value, str) else value


def _named(inputs):
    """Finds each ${name} that stands for an input, whatever the input is called: "num\u00e9ro" and "invoice-no" are names too."""
    return re.compile('|'.join(re.escape('${' + str(key) + '}') for key in inputs) or r'(?!)')


def _resolve(value, inputs):
    if isinstance(value, dict):
        if set(value) == {'$input'}:
            return inputs[value['$input']]
        return {k: _resolve(v, inputs) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, inputs) for v in value]
    if isinstance(value, str):
        return _named(inputs).sub(lambda match: str(inputs[match[0][2:-1]]), value)
    return value


def _goal(goal, inputs):
    for key, value in sorted(inputs.items(), key=lambda pair: len(str(pair[1])), reverse=True):
        if str(value):
            goal = re.sub(r'(?<!\w)' + re.escape(str(value)) + r'(?!\w)', lambda _: '${' + key + '}', goal)
    return goal


def _literals(value, inputs, skip=()):
    """Every word a remembered step would keep as it is, once the inputs are named instead of written."""
    if isinstance(value, dict):
        return [] if set(value) == {'$input'} else [text for key, item in value.items() if key not in skip for text in _literals(item, inputs, skip)]
    if isinstance(value, list):
        return [text for item in value for text in _literals(item, inputs, skip)]
    return [] if value is None else [_named(inputs).sub('', str(value))]


def _fold(text):
    """Without accents, capitals and the different ways to write one letter."""
    plain = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return unicodedata.normalize('NFC', plain).casefold()  # Korean syllables fell apart into letters


def _pieces(text, shown=False):
    """What recognises a typed text when a page shows it again, whole or in part: its telling words ("Welcome, John"), three
    other words in a row, and four digits in a row ("ending in 1234"). A piece that begins with a space tells something only
    within the task where it was typed: "42" is on many pages. `shown` text is searched for all of these."""
    found = {''} if shown else set()
    for line in _fold(unquote(str(text))).splitlines():
        words = re.findall(r'[^\W\d_]+|\d+', line)
        telling = {word for word in words if len(word) > 1 + word.isdecimal() and not _COMMON.fullmatch(word)}
        found |= telling
        found |= {' ' + word for word in words if word.isdecimal()}
        for size in (1, 2, 3):
            for group in zip(*(words[i:] for i in range(size))):
                if not telling.isdisjoint(group):
                    if size > 1 and (shown or len(words) < 5):  # "John Carter" comes back as "johncarter"
                        found.add(''.join(group))
                elif size == 3:
                    found.add(' '.join(group))
                elif shown or size == len(words):
                    found.add(' ' + ' '.join(group))
        if shown:  # and as "jcarter"
            found.update(word[i:j] for word in telling for i in range(len(word)) for j in range(i + 4, min(i + 20, len(word)) + 1))
        for run in re.findall(_UNSPACED + '{2,}', line):
            found.update(map(''.join, zip(run, run[1:])))
        for run in re.findall(r'\d(?:[\W_]*\d){2,}', line):  # "0612345678" comes back as "06 12 34 56 78"
            digits = re.sub(r'\D', '', run)
            found.update({digits[i:i + 4] for i in range(len(digits) - 3)} or {digits})
    return found


def _typed(value, control):
    """The pieces of a text that was typed into this control. The words of a short label were on the page before ("Line" for
    "first line"). A longer name can be the text itself: a field without a label is named after what it holds."""
    text = ' '.join(str(value).split())
    labels = [' '.join(str(control[key]).split()) for key in _SHOWN if control.get(key)]
    return _pieces(value).difference(*(_pieces(label) for label in labels if label.count(' ') < 2 and not text.startswith(label)))


def _repeats(text, held):
    """Does this text show a part of something that was typed? `held` is a list of sets of pieces."""
    pieces = _pieces(text, shown=True)
    # Another chat may type meanwhile, and a set must not grow while Python walks through it, hence the tuple.
    cut = re.findall(r'([^\W\d_]{3,})\.\.\.', _fold(str(text)))  # "Dermatolog\u2026"
    return any(not pieces.isdisjoint(typed) or cut and any(piece.startswith(tuple(cut)) for piece in tuple(typed)) for typed in held)


def plain_line(text):
    """Is this only what any program says ("Details shown", "Page 2 of 5")? A name, an amount or a finding is not. A number
    is one of these unless it counts pages, steps or things on a list."""
    text = _fold(str(text))
    return not re.search(r'\d', _COUNTED.sub('', text)) and all(_COMMON.fullmatch(word) for word in re.findall(r'[^\W\d_]+', text))


def _hide(text, held):
    """The text for the records, without the words that were typed. The rest still says what happened."""
    rest = re.sub(r'\w+', lambda word: '\u2026' if _repeats(word[0], held) else word[0], str(text))
    return f'({len(str(text))} characters)' if _repeats(rest, held) else rest


def _words(text):
    """A label as plain words: "deleteAccount", "delete_account" and "Delete account" are the same, accents are dropped.
    None when it has a letter of a script the lists above do not cover: LAYA cannot tell what such a button does."""
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', str(text))
    text = _fold(text)
    if any(c.isalpha() and 'LATIN' not in unicodedata.name(c, '') for c in text):
        return None
    return ' '.join(re.findall(r'[^\W_]+', text))


def _harmless(label, known):
    label = re.sub(r'\s*\(\d+\)$', '', str(label))  # "Filters (3)"
    return _PLAIN.fullmatch(label) is not None and known.fullmatch(_words(label) or '') is not None


def _only_leads(href):
    """Does the address of a link say no more than where it leads? Browsers write its accents and other scripts as %C3%A9."""
    address = re.sub(r'^\w+://[^/?#]*', '', href)
    while unquote(address) != address:  # an address inside an address is written so twice
        address = unquote(address)
    words = _words(address)
    return words is not None and '\ufffd' not in address and not _PERSON.search(words) and not _ACTS.search(words)


def _unknown_switch(control):
    """A checkbox or switch whose setting was not read: a press may undo what was asked."""
    return str(control.get('role') or '').casefold() in _SWITCHES and all(control.get(key) is None for key in ('checked', 'toggleState', 'selected'))


def _leads_away(href, page):
    """A link that opens another address. "#" and "javascript:" links are buttons in disguise."""
    return re.match(r'https?://', href, re.I) is not None and not href.endswith('#') and href.split('#')[0] != str(page or '').split('#')[0]


def autonomous(action, control=None, page=''):
    """May LAYA take this step alone? `control` is what the surface saw of the target, `page` its address.

    A witnessed step does not become harmless: whatever is not known to be harmless goes to the agent or the person."""
    if not isinstance(action, dict) or action.get('ownerWall') or action.get('irreversible') or not isinstance(action.get('target'), dict):
        return False
    kind, control = action.get('action', action.get('verb')), {**(control or {}), **action['target']}
    role, href = str(control.get('role') or '').casefold(), str(control.get('href') or '')
    labels = [_words(control[key]) for key in _NAMES if control.get(key)]
    writing = role in _WRITING and control.get('type') not in {'range', 'color'}  # a slider is an input too, but not a text
    entered = [] if writing else [action.get('value'), *(action.get('args') or {}).values()]
    said = labels + [_words(value) for value in entered if value]
    if not any(labels) or any(words is None or _PERSON.search(words) for words in said) or not _only_leads(href):
        return False
    if kind == 'scroll':
        return True
    if kind == 'type_text':  # a line break presses Return, which sends or submits
        return writing and not re.search(r'[\r\n\t]', str((action.get('args') or {}).get('text', '')))
    if kind in {'fill', 'set_value'} and writing:
        return kind == 'fill' or role != 'document'  # setting a document replaces all of it
    if kind in {'fill', 'set_value', 'select'}:
        return _CHOOSES.fullmatch(labels[0]) is not None
    if kind == 'submit':
        named = _SEARCH.match(labels[0])  # an input called "q" can also be a question, so its label must begin with the word
        return role == 'searchbox' or named is not None and (named[0] == labels[0] or control.get('inputName') == 'q')
    if kind != 'click':  # keys and drags: their effect depends on where the focus or the pointer is
        return False
    shown = [control[key] for key in _SHOWN if control.get(key)]
    stays_down = control.get('toggleState') is not None or control.get('pressed') is not None  # a button used as a switch
    known = _HARMLESS if role in _LEADS and not stays_down else _OWN_VIEW
    if _unknown_switch(control) or not shown or not all(_harmless(label, known) for label in shown):
        return False
    return role not in {'link', 'hyperlink'} or _leads_away(href, page)


def _rows(state):
    """The controls of a state; a browser row names its control in 'target', a desktop row in itself."""
    return [{**row, **(row.get('target') or {})} for row in state.get('controls') or [] if isinstance(row, dict)]


def _other_site(frame, page):
    """A frame of another site cannot be read: the invoice in it can change while this page stays the same."""
    try:
        here, there = urlsplit(page), urlsplit(urljoin(page, str(frame or '')))
    except ValueError:  # no address at all
        return True
    return there.scheme in {'http', 'https'} and (there.scheme, there.netloc) != (here.scheme, here.netloc)


def _not_identified(surface, state):
    """Why this page cannot be told from every other one, or ''. Two invoices can share the path and every button and
    differ only in the address, the title or the text. The browser adapter gives those three as 'identity', a desktop
    adapter the window 'title' beside its full list of controls."""
    rows, page = _rows(state), state.get('identity')
    if state.get('truncated') or surface != 'browser' and state.get('complete') is not True:
        return NOT_READ
    if surface == 'browser':
        named = isinstance(page, dict) and bool(page.get('url')) and all(isinstance(page.get(key), str) for key in ('url', 'title', 'text'))
    else:
        named = isinstance(state.get('title'), str)
    if not named:
        return NOT_NAMED
    if surface == 'browser' and not page['text'].strip():
        return NOT_READ  # drawn, not written: a chart or a game shows other things under the same address
    if surface == 'browser' and any(_other_site(frame, page['url']) for frame in state.get('frames') or ()):
        return FRAME_UNREAD
    if any(map(_unknown_switch, rows)):
        return SWITCH_UNREAD
    if any(isinstance(row.get('value'), dict) and row['value'].get('satisfied') is False for row in rows):
        return FIELD_DIFFERS  # known only to hold something else than the input
    return ''


def _control(state, target):
    """The one control of this page that the target names, or None."""
    found = [row for row in _rows(state) if target and all(row.get(key) == value for key, value in target.items())]
    return found[0] if len(found) == 1 else None


def _entered(state):
    """What the fields of this page hold, each with its field. A person or an agent typed it, so no record may repeat it."""
    held = []
    for row in _rows(state):
        if isinstance(row.get('value'), str) and _ENTERS & set(row.get('actions') or ()):
            held.append((row['value'], row))
        elif row.get('value') is None and str(row.get('role')).casefold() in _WRITING:  # not read, so its name can be its text
            held += [(row[key], {}) for key in _SHOWN if row.get(key)]
    return held


def _given(action):
    """What a step types or chooses."""
    args = action.get('args') or {}
    return [value for value in (action.get('value'), args.get('text'), args.get('value')) if value is not None]


def _shown(action, held):
    """The action as the records keep it: which control, never what was entered."""
    def hidden(value):
        return f'({len(str(value))} characters)'
    shown = {key: action[key] for key in ('action', 'verb') if key in action}
    for key in ('target', 'destination'):
        if isinstance(action.get(key), dict):  # an unlabelled text area is named after its own text
            shown[key] = {k: v if k in _FIXED or v is None else _hide(v, held) for k, v in action[key].items()}
    if action.get('value') is not None:
        shown['value'] = hidden(action['value'])
    if isinstance(action.get('args'), dict):
        shown['args'] = {k: v if k in {'direction', 'amount', 'keys'} or k == 'key' and len(str(v)) > 1 else hidden(v)
                         for k, v in action['args'].items()}
    return shown


# The pieces of what was typed in each workspace since Neyvia started, in memory only and only to recognise it: a later
# page, or the next task, may show it again. A set, so a page that is opened again and a line that is edited add nothing.
_TYPED = {}
_MOST = 200_000  # about 20 MB, far more different words than a person types
_CLEAN = set()  # the workspaces that were looked through for what earlier versions left


def _drop_old_lessons(root):
    """Earlier versions kept the whole page and what was typed in a lesson. No page can match these lessons any more."""
    from .laya_instant import store
    if not (root / '.neyvia/laya/instant.sqlite').exists():
        return
    episodes = store(str(root))
    with episodes.lock:
        episodes.refresh()
        old = {row['_mark'] for row in episodes.rows if row['domain'].startswith('scene:drive:')
               and not (isinstance(row['input'], dict) and 'fingerprint' in row['input'])}
        if old:  # in one go: forget() takes 20 ms for each, and there can be thousands
            episodes._write([{'kind': 'forget', 'source': mark, 'at': time.time()} for mark in sorted(old)])


def _clean_old_records(root):
    """The same for the recorded steps: they stay, without what was typed."""
    from . import laya_ledger
    from .durability import atomic_write_bytes
    path, rows, old, typed = root / '.neyvia/laya/decisions.jsonl', {}, set(), set()
    if not path.exists():
        return
    with laya_ledger._LOCK:
        lines = path.read_bytes().splitlines(keepends=True)
        for number, line in enumerate(lines):
            try:
                row = json.loads(line) if b'.drive"' in line else None
            except ValueError:
                continue  # half a line, from a crash
            if not isinstance(row, dict) or not isinstance(row.get('action'), dict):
                continue
            rows[number], action = row, row['action']
            plain = [value for value in _given(action) if not _HIDDEN.fullmatch(str(value))]
            if plain or 'expect' in action:
                old.add(number)
            for value in plain:
                typed |= {piece for piece in _typed(value, action.get('target') or {}) if piece[:1] != ' '}
        if not old:
            return
        for number, row in rows.items():
            action, detail = _shown(row['action'], [typed]), str(row.get('detail') or '')
            if number in old and str((action.get('target') or {}).get('role')).casefold() in _WRITING:  # its name can be its own text
                action['target'] = {'role': action['target']['role']}
            row.update(action=action, detail=detail if detail in _REASONS else _hide(detail, [typed]))
            lines[number] = json.dumps(row, ensure_ascii=False).encode() + b'\n'
        atomic_write_bytes(path, b''.join(lines))


class Driver:
    def __init__(self, root, surface, goal, *, inputs=None, scope='', task_id=None, chat='', private=False):
        self.root, self.surface, self.goal = Path(root).resolve(), str(surface), str(goal)
        self.inputs, self.scope = dict(inputs or {}), str(scope)
        # The chat whose agent acts. Every recorded step names it: shared state (a browser tab, a desktop session)
        # shows these steps to every chat, and the judge counts only a chat's own (trajectory_judge.trajectory).
        self.chat = str(chat or '')
        self.private = bool(private)  # a private tab leaves nothing on disk: no receipt, no lesson
        self.task_id = task_id or uuid.uuid4().hex
        self.began = time.monotonic()
        self.rows = []
        self.typed = set()  # in this task, down to a single digit
        self.typed_before = _TYPED.setdefault(str(self.root), set())  # a private tab's too: another tab may show it again
        self.reasons = set(_REASONS)
        if self.root not in _CLEAN:
            try:
                _drop_old_lessons(self.root)
                _clean_old_records(self.root)
                _CLEAN.add(self.root)
            except Exception:  # a file is in use: the next task tries again
                pass
        self.domain = 'scene:drive:' + self.surface

    def observe(self, state):
        """One digest of the goal, its inputs and the whole page: another person, record or amount is another situation.
        Only the digest is stored, never the page or what was entered in it. An accent or a space that is only encoded in
        another way looks the same, so it is the same."""
        context = _json({'scope': self.scope, 'goal': self.goal, 'inputs': self.inputs, 'state': state})
        context = unicodedata.normalize('NFC', context).replace('\u00a0', ' ').replace('\u202f', ' ')
        fingerprint = hashlib.sha256(context.encode()).hexdigest()
        return {'state': {'scope': self.scope, 'fingerprint': fingerprint}, 'fingerprint': fingerprint}

    def _may(self, state, action):
        control = _control(state, action.get('target')) if isinstance(action, dict) else None
        return control is not None and autonomous(action, control, (state.get('identity') or {}).get('url'))

    def ask(self, state, *, fallback=None):
        from .laya_instant import query
        started = time.perf_counter()
        unknown = 'private' if self.private else _not_identified(self.surface, state)
        instant = {'escalate': True, 'reason': unknown} if unknown else query(self.root, self.domain, self.observe(state)['state'])
        verdict, theirs = instant, None
        # Approximate episode matches are advisory until this action domain has
        # its own held-out calibration. Structural exact matches retain bindings.
        admitted = not instant.get('escalate') and instant.get('confidenceKind') == 'explicit-exact-replay'
        if not admitted and not instant.get('conflict') and fallback and not self.private:
            try:
                verdict = theirs = fallback() or {}
                admitted = verdict.get('route') == 'laya' and verdict.get('confidence', 0) >= GATE
            except Exception as error:
                verdict = {'reason': f'{NOT_ASKED} ({type(error).__name__})', 'source': 'transformer-unavailable'}
        action = None
        if admitted:
            try:
                candidate = verdict.get('action', verdict.get('answer'))
                action = _resolve(json.loads(candidate) if isinstance(candidate, str) else candidate, self.inputs)
                admitted = self._may(state, action)
            except (TypeError, ValueError, KeyError):
                admitted = False
        reason = None if admitted else (instant if unknown else verdict).get('reason') or NOT_HARMLESS
        if reason and (unknown or verdict is not theirs):
            self.reasons.add(reason)
        return {'route': 'laya' if admitted else 'escalate', 'action': action if admitted else None,
                'source': verdict.get('source', 'laya-instant'), 'confidence': verdict.get('confidence', 0),
                'confidenceKind': verdict.get('confidenceKind'), 'episodeId': verdict.get('episodeId'),
                'reason': reason,
                'latencyMs': round((time.perf_counter() - started) * 1000, 3)}

    def _remember(self, state, action):
        for value, control in [(value, action.get('target') or {}) for value in _given(action)] + _entered(state):
            self.typed |= _typed(value, control)
        self.typed_before.update(piece for piece in self.typed if piece[:1] != ' ')
        if len(self.typed_before) > _MOST:
            self.typed_before.add('')  # which every shown text has: from now on LAYA learns nothing, rather than forget

    def _held(self, action, *, telling=False):
        """All that was typed, for _repeats: in this workspace, in this task, and the inputs. The input that this step types
        is already among them."""
        entered = {str(action.get('value')), *map(str, (action.get('args') or {}).values())}
        inputs = set().union(*(_pieces(value) for value in self.inputs.values() if str(value) not in entered))
        return [self.typed_before, {piece for piece in inputs if piece[:1] != ' '}] if telling else [self.typed_before, self.typed, inputs]

    def _row(self, state, action, *, who, verified, latency_ms, tokens=None, source='', dispatched=True, reason='', confidence=None, confidence_kind=None, chat=None):
        from .laya_ledger import record
        given = action if isinstance(action, dict) else {}
        self._remember(state, given)
        if reason not in self.reasons:  # the text of an error or of a model may repeat what was typed
            reason = _hide(reason, self._held({}))
        values = dict(decision=str(given.get('action', given.get('verb', 'escalate'))),
                      outcome='answered' if who == 'laya' and verified else 'deterministic' if who == 'agent' else 'escalated',
                      confidence=confidence, confidenceKind=confidence_kind,
                      taskId=self.task_id, step=sum(r['dispatched'] for r in self.rows) + int(dispatched),
                      surface=self.surface, chatId=self.chat if chat is None else str(chat or ''),
                      decidedBy=who, source=source, action=_shown(given, self._held(given, telling=True)) if given else action,
                      verified=verified, dispatched=dispatched, tokens=tokens, fingerprint=self.observe(state)['fingerprint'], detail=reason)
        if self.private:
            row = {'at': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), 'task': self.surface,
                   'path': self.surface + '.drive', 'latencyMs': round(latency_ms, 2), 'tokensKeptOut': 0, 'tokensCounted': False, **values}
        else:
            row = record(self.root, task=self.surface, path=self.surface + '.drive', latency_ms=latency_ms,
                         prompt_text=_json(state) if who == 'laya' and verified else None, **values)
        self.rows.append(row)
        return row

    def escalate(self, reason, *, state=None, action=None, latency_ms=0):
        row = self._row(state or {}, action, who='escalate', verified=False, latency_ms=latency_ms,
                        dispatched=False, reason=reason)
        return {'ok': False, 'route': 'escalate', 'reason': reason, 'action': action, 'row': row}

    def _template(self, action):
        """The step as it is remembered, or None when it would keep something that was entered: an input is stored by its
        name, any other typed text is not stored at all, and then the step cannot be repeated."""
        template = _bind({key: action[key] for key in ('action', 'verb', 'target', 'destination', 'value', 'args', 'expect') if key in action}, self.inputs)
        typed = [template.get('value'), *(v for k, v in (template.get('args') or {}).items() if k not in {'direction', 'amount'})]
        kept = _literals([template.get(key) for key in ('target', 'destination', 'expect')], self.inputs, skip=_FIXED)
        held = self._held(action)
        if any(_literals(typed, self.inputs)) or any(_repeats(text, held) for text in kept):
            return None
        return template

    def _learn(self, state, action, evidence):
        from .laya_instant import store
        if evidence.get('passed') is not True or not evidence.get('receipt') or evidence.get('verifier') in {None, '', 'laya', 'self', 'user'}:
            return {'learned': False, 'reason': 'independent-verification-required'}
        if self.private or _NO_GOAL.fullmatch(self.goal):
            return {'learned': False, 'reason': 'private' if self.private else 'no-goal'}
        unknown = _not_identified(self.surface, state)
        if unknown:
            return {'learned': False, 'reason': unknown}
        if _control(state, action.get('target')) is None:
            return {'learned': False, 'reason': NOT_ONE_CONTROL}
        if not self._may(state, action):
            return {'learned': False, 'reason': 'owner-wall'}
        if action.get('action', action.get('verb')) in {'click', 'submit'} and not action.get('expect'):
            return {'learned': False, 'reason': 'Nothing was named that shows the click worked, so it cannot be checked next time'}
        template = self._template(action)
        if template is None:
            return {'learned': False, 'reason': 'Typed text is never stored, so only a value given as an input can be repeated'}
        named, proof = (set(_literals(template.get(key), self.inputs, skip=_FIXED)) for key in ('target', 'expect'))
        if not all(map(plain_line, proof - named)):
            return {'learned': False, 'reason': PROOF_TELLS}
        try:
            return store(str(self.root)).learn(self.domain, self.observe(state)['state'], _json(template),
                                               source=str(evidence['receipt']), evidence=evidence)
        except Exception as error:
            return {'learned': False, 'reason': type(error).__name__}

    def _invalidate(self, state):
        from .laya_instant import store, input_key
        try:
            episodes = store(str(self.root))
            key = input_key(self.observe(state)['state'])
            with episodes.lock:
                episodes.refresh()
                sources = {r['source'] for r in episodes.rows if r['domain'] == self.domain and r['key'] == key}
            episodes.forget(*sources)
        except Exception:
            pass

    def learn_by_watching(self, state, action, *, verified, evidence, latency_ms=0, tokens=None, source='agent', chat=None):
        row = self._row(state, action, who='agent', verified=bool(verified), latency_ms=latency_ms,
                        tokens=tokens, source=source, chat=chat)
        if not verified:
            self._invalidate(state)
            return {'learned': False, 'reason': 'postcheck-failed', 'row': row}
        # A tab keeps its driver after the goal was left unfinished; what happens there later is not an answer to it.
        if row['chatId'] != self.chat or time.monotonic() - self.began > LESSON_S:
            return {'learned': False, 'reason': 'This step was not taken for the goal this tab was given', 'row': row}
        return {**self._learn(state, action, evidence), 'row': row}

    def execute(self, state, decision, *, dispatch, postcheck, allowed, rollback=None):
        started = time.perf_counter()
        def admission_ms():
            return (time.perf_counter() - started) * 1000 + decision.get('latencyMs', 0)
        action = decision.get('action')
        if decision.get('route') != 'laya' or not self._may(state, action):
            return self.escalate(decision.get('reason') or 'owner-wall', state=state, action=action, latency_ms=admission_ms())
        try:
            if not allowed(action):
                return self.escalate('grant-or-target-refused', state=state, action=action, latency_ms=admission_ms())
        except Exception as error:
            return self.escalate(str(error), state=state, action=action, latency_ms=admission_ms())
        effect, reason = {}, ''
        try:
            effect = dispatch(action)
            verified = postcheck(action, effect) is True
        except Exception as error:
            verified, reason = False, str(error)
            effect = getattr(error, 'receipt', {})
        elapsed = (time.perf_counter() - started) * 1000 + decision.get('latencyMs', 0)
        row = self._row(state, action, who='laya', verified=verified, latency_ms=elapsed, tokens=0,
                        source=decision.get('source', ''), reason=reason or ('' if verified else 'postcheck-failed'),
                        confidence=decision.get('confidence'), confidence_kind=decision.get('confidenceKind'))
        learned = {'learned': False}
        if not verified:
            self._invalidate(state)
            if rollback:
                try:
                    rollback(action, effect)
                except Exception:
                    row['rollbackFailed'] = True
        elif decision.get('confidenceKind') == 'explicit-exact-replay':
            learned['reason'] = 'already-known'  # one more copy of the same lesson would only make the store grow
        else:
            learned = self._learn(state, action, {'passed': True, 'receipt': self.task_id + ':' + str(row['step']),
                                                'verifier': self.surface + '-effect-postcheck'})
        return {'ok': verified, 'route': 'laya' if verified else 'escalate', 'action': action,
                'effect': effect, 'row': row, 'learned': learned, 'reason': reason or (None if verified else 'postcheck-failed')}

    def summary(self):
        return drive_summary(self.rows, self.task_id)


def drive_summary(rows, task_id):
    """One receipt-based calculation for the pane and workspace report."""
    from .laya_ledger import counted
    steps = [r for r in rows if r.get('dispatched')]
    return {'taskId': task_id, 'layaSteps': sum(r['decidedBy'] == 'laya' and r['verified'] for r in steps),
            'totalSteps': len(steps), 'tokensKeptOut': sum(counted(r) for r in steps),
            'steps': rows.copy()}
