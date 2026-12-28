"""Send, pay and delete stay with the person in Neyvia's browser, in every permission mode.

owner_trust.STILL_ASKS keeps "sending messages to other people" and "spending money" with Paul even in a Full-access
chat, but that rule lived on harness approval cards: a Full-access Claude Code chat never raises one for a Neyvia
browser call, so on 11 Dec an agent pressed Send on a webmail page and nobody was asked. This gate sits on the browser's
own action path (visible and headless tabs, single actions and batches):

- An agent's click or submit on a control whose own words are a send or pay step ("Send", "Pay £18.40", "Place order",
  "Envoyer", "Payer"), or a delete ("Delete account", "Empty trash") on any site but this PC's own pages, raises one
  approval card in the chat: "<app> needs your approval", Approve / Deny, naming the button and the page. Enter on the
  control counts as pressing it. The call fails with ``owner_step`` and the agent ends its turn.
- Words are never complete, so ``_net`` stands under them in every language: a press that hands in filled-in text, a card or a
  password, a button beside a saved card or words that something will be charged, and a button without words, count as such a
  step too, unless they plainly only search, filter, go on or go back.
- Only the card's own Approve button, "Approve" or a plain yes is a yes (plain_answers). Other words go to the agent.
- The person's Approve lets exactly that press through once (same chat, same page host, the same one of the buttons with
  these words, and the form still says what the card showed: see ``_agreed``) within an hour of the ask; Deny, or no
  answer, keeps it blocked. Owner calls (their own clicks) never pass through here.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

# The control's own words in English, French, German, Spanish, Italian and Portuguese. Narrow on purpose: "Submit" on a
# search box is not a send, and Checkout, Reply, Share, Comment or a bare Confirm mostly open the next page. A word that
# also means something else ("Zahlen" numbers, "Ordina per" sort by) counts only where it stands as the button's order.
_SIGN = (
    r"\b(?:(?:e-?)?sign (?:(?:and|&) (?:send|submit|return|finish)|(?:the |this |your )?(?:document|contract|agreement|lease|form|petition|now|here))|"
    r"(?:adopt|agree|accept|review|click) (?:and|&|to) sign|finish signing|unterschreiben|unterzeichnen|signieren|"
    r"signer(?: (?:le |ce |votre )?(?:document|contrat|bail))?|firmar|firma (?:ora|adesso|(?:il |questo )?(?:documento|contratto))|firmare|"
    r"assinar (?:agora|(?:o |este )?(?:documento|contrato)))\b|\A\W*(?:e-?)?sign\W*\Z")
# The same orders in other languages, only on a control that says little else. The two below differ in what the card calls them.
_SHORT = r"\A(?=.{1,60}\Z).*?"
_MORE_SEND = _SHORT + (
    r"(?:\b(?:verzenden|versturen|verstuur|publiceren|wyślij|opublikuj|gönder|yayınla|отправить|опубликовать|разместить|надіслати|відправити|"
    r"опублікувати|skicka|publicera|publiser|udgiv|lähetä|julkaise|odeslat|publikovat|elküldés|küldés|trimite|publică|αποστολή|δημοσίευση|"
    r"إرسال|ارسال|أرسل|نشر|שלח|שליחה|פרסם|भेजें|kirim|gửi|đăng bài)\b"
    r"|送信(?!済|者|元|履歴|先)|投稿する|公開する|\A投稿\Z|(?<!已)(?:发送|發送|傳送)(?!记录|記錄|设置|設定)|(?<!已)(?:发布|發佈|发表|發表)(?!会|會|于|於|日|时|時)|보내기|전송|게시하기)")
_MORE_SPEND = _SHORT + (
    r"(?:\b(?:betalen|betaal|kopen|koop nu|bestelling plaatsen|doneren|geld overmaken|(?:boeking|bestelling|betaling) (?:bevestigen|voltooien|afronden)|"
    r"zapłać|płacę|kup|kupuję|zamawiam|złóż zamówienie|przelej|wpłać|(?:potwierdź|sfinalizuj) (?:płatność|zamówienie|rezerwację|zakup)|"
    r"öde|ödeme yap|satın al|sipariş ver|bağış yap|(?:ödemeyi|siparişi|rezervasyonu) (?:onayla|tamamla)|"
    r"оплатить|заплатить|купить|оформить заказ|перевести (?:деньги|средства)|пожертвовать|подтвердить (?:заказ|оплату|платёж|платеж|бронирование|покупку)|"
    r"сплатити|оплатити|купити|замовити|betala|köp|köp nu|beställ|donera|(?:slutför|bekräfta) (?:köp|köpet|beställning|beställningen|betalning|betalningen|bokning|bokningen)|"
    r"betal|kjøp|køb|bestill|bestil|(?:fullfør|bekreft|gennemfør|bekræft) (?:kjøp|kjøpet|køb|købet|bestilling|bestillingen|betaling|betalingen|bestillingen)|"
    r"maksa|osta|tilaa|vahvista (?:tilaus|maksu|varaus)|zaplatit|koupit|objednat|kifizetem|fizetés|megrendelem|megveszem|plătește|cumpără|comandă|"
    r"πληρωμή|αγορά|ادفع|دفع الآن|الدفع الآن|شراء|اشتر|اشتري|تبرع|تأكيد (?:الطلب|الدفع|الحجز|الشراء)|שלם|לתשלום|קנה עכשיו|भुगतान करें|खरीदें|"
    r"bayar|beli sekarang|pesan sekarang|thanh toán|mua ngay|đặt hàng)\b"
    r"|(?:お)?支払(?:う|いを|い手続き|いする)|購入(?:する|を確定|手続き|を完了)|\A(?:お支払い|支払い|購入|注文)\Z|注文(?:する|を確定|確定|を完了)|寄付する|振り?込む|予約(?:を確定|確定|を完了)|今すぐ買う"
    r"|(?<!已)(?:支付|付款|购买|購買|下单|下單|转账|轉帳|轉賬|捐款)(?!宝|寶|方式|记录|記錄|历史|歷史|紀錄)|(?:提交|确认|確認)(?:订单|訂單|支付|付款|预订|预定|預訂|購買|购买)"
    r"|결제하기|지금 결제|\A결제\Z|구매하기|바로 ?구매|주문하기|송금하기|기부하기|예약 확정)")
_NOW = r"(?=\s*$|\s+(?:now|jetzt|ora|adesso|subito|ahora|ya|agora|con|money|funds|to|\d)|\s*[£$€])"
STEP = re.compile(
    r"\b(?:send|reply all|pay|buy|purchase|place (?:your |my |the |a )?(?:order|bid)|order now|bid now|confirm (?:and |& )?pay|publish|post|"
    r"donate|withdraw|(?:submit|confirm|complete|make|authori[sz]e|finish|approve|schedule) (?:your |my |the |this |a )?"
    r"(?:order|payment|purchase|transfer|donation|bid)|"
    r"envoyer|payer|acheter|commander|publier|passer (?:la |ma |votre )?commande|faire un don|"
    r"(?:valider|confirmer|effectuer|finaliser) (?:le |la |l['’]|mon |ma |votre |un )?(?:paiement|commande|achat|virement)|"
    r"senden|absenden|abschicken|bezahlen|kaufen|bestellen|überweisen|veröffentlichen|spenden|kauf abschließen|"
    r"(?:zahlung|bestellung|überweisung) (?:bestätigen|abschließen|aufgeben|ausführen)|"
    r"enviar|pagar|comprar|publicar|transferir|donar|doar|encomendar|"
    r"(?:realizar|hacer|confirmar|finalizar|tramitar|efetuar|fazer) (?:el |la |o |a |un |uma? |mi |tu |su |meu |minha )?"
    r"(?:pedido|pago|pagamento|transferencia|transferência|donación|doação)|confirmar (?:la |a |mi |minha )?compra|"
    r"invia|inviare|pagare|acquista|acquistare|comprare|trasferisci|"
    r"(?:effettua|conferma|completa) (?:il |l['’]|un )?\s?(?:ordine|pagamento|acquisto|bonifico)|"
    # The last button of a booking, a contract or an application. "Book now" and "Reserve" often only open the next page: _LIKELY.
    r"(?:complete|confirm|finish|finali[sz]e|submit) (?:your |my |the |this )?(?:booking|reservation|stay|trip|checkout|application|subscription)|"
    r"(?:confirm|agree|accept|review) (?:and|&) (?:book|reserve|order|subscribe)|"
    r"(?:zahlungspflichtig|kostenpflichtig|verbindlich) (?:buchen|reservieren|abonnieren|anmelden)|"
    r"(?:buchung|reservierung|bewerbung) (?:(?:jetzt|verbindlich) )?(?:bestätigen|abschließen|abschliessen)|"
    r"(?:confirmer|valider|finaliser|terminer) (?:et réserver|(?:la |ma |votre )?réservation)|"
    r"(?:confirmar|finalizar|completar|realizar|concluir) (?:y reservar|e reservar|(?:la |mi |tu |su |a |minha |sua )?reserva(?:ción)?)|"
    r"(?:conferma|completa|finalizza|concludi) (?:e prenota|(?:la )?(?:tua |mia )?prenotazione))\b"
    r"|\b(?:transfer|zahlen|paga|compra|ordina|pubblica|dona)\b" + _NOW +
    "|" + _SIGN + "|" + _MORE_SEND + "|" + _MORE_SPEND, re.I)
SIGN = re.compile(_SIGN, re.I)
SPEND = re.compile(
    _MORE_SPEND + r"|\b(confirm (?:your |my )?(?:stay|trip)|booking|book|reservation|reserve|checkout|subscription|subscribe|buchen|buchung|reservieren|reservierung|abonnieren|"
    r"réserver|réservation|reservar|reserva|reservación|prenota|prenotazione|pay|payer|buy|bid|acheter|purchase|order|payment|donate|donation|withdraw|transfer|commander|commande|paiement|achat|virement|don|"
    r"bezahlen|zahlen|zahlung|kaufen|kauf|bestellen|bestellung|überweisen|überweisung|spenden|pagar|comprar|compra|pedido|pago|"
    r"transferir|transferencia|transferência|donar|donación|doar|doação|encomendar|paga|pagare|pagamento|acquista|acquistare|"
    r"acquisto|comprare|ordina|ordine|trasferisci|bonifico|dona)\b", re.I)
# Deleting is the browser's own rule: neyvia_cua reads STEP, and there an agent may delete in the app it launched itself.
DELETE = re.compile(
    r"(?<!don't )(?<!don’t )(?<!not )\b(?:delete|(?:confirm|approve) (?:the )?deletion|erase|destroy|empty (?:the |your )?(?:trash|bin|recycle bin)|(?:close|remove) (?:my |your |this |the )?account|"
    r"remove (?:permanently|forever)|supprimer|effacer|vider la corbeille|löschen|papierkorb leeren|eliminar|borrar|vaciar (?:la )?papelera|"
    r"elimina|eliminare|cancella|svuota (?:il )?cestino|excluir|apagar|esvaziar (?:a )?lixeira|"
    r"verwijderen|verwijder|usuń|skasuj|sil|удалить|видалити|radera|slett|slet|poista|smazat|odstranit|törlés|șterge|διαγραφή|حذف|מחק|हटाएं|hapus|xóa)\b"
    r"|(?<!已)(?:删除|刪除)|削除(?!済)|삭제", re.I)
_BASKET = re.compile(
    r"\b(basket|cart|bag|panier|warenkorb|carrito|cesta|carrello|carrinho|filters?|filtres?|filtros?|filtri|winkelwagen|winkelmandje|koszyka?|"
    r"sepet\w*|корзин\w*|кошик\w*|varukorg\w*|handlekurv\w*|kurv\w*|ostoskori\w*|košík\w*|filtr\w*|фильтр\w*)\b|カート|かご|购物车|購物車|장바구니|سلة|筛选|篩選", re.I)
# What may stand before the delete word on a link that deletes, rather than on one to read about deleting.
_SURELY = re.compile(r"(?:yes|ok|okay|confirm|permanently|oui|confirmer|ja|endgültig|sí|sì|sim|confirmar|conferma)\W*", re.I)
_AT_THE_END = frozenset({"löschen", "verwijderen", "削除", "删除", "刪除", "삭제"})  # these stand after what they delete

# "Continue with Google": one press signs in with an account the browser already knows.
_ACCOUNT = r"(?:google|apple|microsoft|facebook|github|gitlab|linkedin|twitter|x|amazon|paypal|yahoo|okta|slack|discord|steam|sso|(?:a |your )?passkey|franceconnect|itsme|bankid|kakao|naver|line|wechat|vk|яндекс|yandex)"
_ENTER = (r"(?:continue|sign ?in|sign ?up|log ?in|register|join|weiter|fortfahren|anmelden|einloggen|registrieren|continuer|se connecter|connexion|s['’]inscrire|"
          r"iniciar sesión|continuar|acceder|registrarse|entrar|iniciar sessão|accedi|continua|registrati|doorgaan|inloggen|aanmelden|zaloguj(?: się)?|kontynuuj|"
          r"войти|продолжить|увійти|logga in|fortsätt|logg inn|fortsett|log ind|fortsæt|kirjaudu|jatka|přihlásit(?: se)?|pokračovat|giriş yap|devam et|oturum aç)")
_WITH = r"(?:with|using|via|mit|über|avec|con|com|met|przez|z|с|через|за допомогою|med|s|pomocí)"
SIGN_IN_WITH = re.compile(
    rf"\A(?=.{{1,70}}\Z)(?:.*\b{_ENTER} {_WITH} {_ACCOUNT}\b|{_WITH} {_ACCOUNT} {_ENTER}\b|{_ACCOUNT} (?:ile|hesabıyla) {_ENTER}\b"
    rf"|{_ACCOUNT} ?(?:で(?:ログイン|続行|続ける|サインイン)|(?:계정으로|로) ?(?:로그인|계속))|(?:使用|用|通过|透過) ?{_ACCOUNT} ?(?:账号|帳號|帐号)?(?:登录|登入|继续|繼續))", re.I)

# Under the words, for a press on a page whose form or surroundings hold something (``holds`` from browser_dom.js). These plainly
# do no more than look, go back or change what is on the page ...
_LOOKS = re.compile(
    r"\A\W*(?:(?:cancel|back|go back|previous|close|dismiss|reset|clear|discard|edit|change(?! (?:my |your )?(?:plan|password|e-?mail|subscription))|remove|show|hide|view|see|more|less|details|help|learn more|preview|"
    r"search|find|filter|sort|look up|get (?:directions|results)|check (?:availability|price|prices|spelling|dates)|calculate|convert|translate|compare|refresh|reload|update results|"
    r"add (?:to (?:basket|cart|bag)|another|item|row|image|photo|file|link)|attach|insert|upload|choose|select|browse|bold|italic|underline|emoji|gif|save (?:as )?draft|print|copy|download|"
    r"swap|switch|apply (?:filters?|coupon|code|voucher|discount|promo(?: code)?|gift card)|accept (?:all )?cookies|(?:accept|reject|allow) all|necessary only|"
    r"abbrechen|zurück|schließen|zurücksetzen|leeren|bearbeiten|ändern|entfernen|anzeigen|ausblenden|mehr|hilfe|vorschau|suchen?|finden|filtern|sortieren|"
    r"verfügbarkeit prüfen|berechnen|umrechnen|übersetzen|vergleichen|aktualisieren|in den warenkorb|anhängen|hinzufügen|entwurf speichern|einlösen|alle (?:akzeptieren|ablehnen)|"
    r"annuler|retour|précédent|fermer|réinitialiser|effacer les filtres|modifier|changer|retirer|afficher|masquer|voir|plus|aide|aperçu|rechercher|chercher|trouver|filtrer|trier|"
    r"calculer|convertir|traduire|comparer|actualiser|ajouter au panier|joindre|enregistrer le brouillon|tout (?:accepter|refuser)|"
    r"cancelar|volver|atrás|anterior|cerrar|restablecer|limpiar|editar|cambiar|quitar|mostrar|ocultar|ver|más|ayuda|vista previa|buscar|encontrar|ordenar|calcular|traducir|"
    r"añadir (?:al carrito|a la cesta)|adjuntar|guardar borrador|(?:aceptar|rechazar) (?:todo|todas|cookies)|"
    r"annulla|indietro|precedente|chiudi|reimposta|modifica|cambia|rimuovi|mostra|nascondi|vedi|altro|aiuto|anteprima|cerca|trova|filtra|ordina per|calcola|converti|traduci|"
    r"confronta|aggiorna|aggiungi al carrello|allega|salva bozza|(?:accetta|rifiuta) tutt[io]|"
    r"voltar|fechar|redefinir|limpar|alterar|remover|ocultar|mais|ajuda|pré-visualizar|pesquisar|procurar|traduzir|adicionar ao carrinho|anexar|salvar rascunho|(?:aceitar|rejeitar) (?:tudo|todos)|"
    r"annuleren|terug|sluiten|wissen|bewerken|wijzigen|zoeken?|filteren|sorteren|vertalen|in winkelwagen|"
    r"anuluj|wstecz|zamknij|wyczyść|edytuj|zmień|szukaj|wyszukaj|filtruj|sortuj|dodaj do koszyka|"
    r"iptal|geri|kapat|temizle|düzenle|ara|filtrele|sırala|sepete ekle|"
    r"отмена|отменить|назад|закрыть|очистить|изменить|найти|поиск|искать|фильтр|сортировать|в корзину|показать|"
    r"avbryt|tillbaka|stäng|rensa|redigera|ändra|sök|filtrera|sortera|tilbake|tilbage|lukk|luk|rediger|søk|søg|annuller|peruuta|takaisin|sulje|muokkaa|hae|etsi|suodata|"
    r"zrušit|zpět|zavřít|hledat|vyhledat|إلغاء|رجوع|إغلاق|بحث|تصفية|ביטול|חזרה|חיפוש|batal|kembali|cari|hủy|quay lại|tìm kiếm)\b"
    r"|キャンセル|戻る|閉じる|編集|変更|検索|絞り込み|並べ替え|カートに(?:入れる|追加)|取消|返回|关闭|關閉|编辑|編輯|修改|搜索|搜尋|查找|筛选|篩選|排序|加入(?:购物车|購物車)|취소|뒤로|닫기|수정|검색|필터|장바구니)", re.I)
# ... and these only open the next page. With a card or a password filled in they are no longer that harmless.
_ONWARD = re.compile(
    r"\A\W*(?:(?:next|continue|proceed|go on|skip|not now|later|weiter|fortfahren|nächste|überspringen|später|suivant|continuer|passer|plus tard|siguiente|continuar|seguir|omitir|"
    r"avanti|continua|prosegui|salta|próximo|seguinte|avançar|pular|volgende|doorgaan|verder|overslaan|dalej|kontynuuj|pomiń|ileri|devam(?: et)?|atla|далее|продолжить|пропустить|"
    r"nästa|fortsätt|hoppa över|neste|fortsett|næste|fortsæt|seuraava|jatka|další|pokračovat|التالي|متابعة|הבא|המשך|berikutnya|lanjut(?:kan)?|tiếp(?: tục| theo)?)\b"
    r"|次へ|進む|続ける|続行|スキップ|下一步|继续|繼續|跳过|跳過|다음|계속|건너뛰기)", re.I)
# On a button that posts a form these mean it; on a link or a plain button they mostly open the next page.
_LIKELY = re.compile(
    r"\b(?:book|reserve|rent|start (?:my |your )?(?:free )?(?:trial|membership|subscription)|upgrade|renew|top up|add funds|buchen|reservieren|verlängern|aufladen|mieten|"
    r"réserver|renouveler|recharger|louer|reservar|renovar|recargar|alquilar|prenota|rinnova|ricarica|noleggia|carregar|boeken|verlengen|zarezerwuj|rezervasyon yap|"
    r"забронировать|boka|bestill time|varaa)\b|予約する|预订|預訂|예약하기", re.I)
_AND = re.compile(r"\s*(?:&|\+|:|\b(?:and|then|und|et|y|e|en|i|ve|och|og|ja|a)\b)\s*", re.I)
NO_WORDS = "a button without words"
# After "and" these are no longer only a look or the next page.
_MEANT = re.compile(r"\b(?:submit|confirm|finish|complete|accept|agree|sign|join|request|register|apply|absenden|abschicken|bestätigen|abschließen|valider|confirmer|terminer|soumettre|"
                    r"confirmar|finalizar|firmar|aceptar|conferma|completa|firma|accetta|concluir|assinar|aceitar)\b", re.I)
_CLOSES = re.compile(r"[\s×✕✖✗✘⨯‹«<←↩⋯…⋮.+\-−–☰≡?ⓘ]+")  # close, back, menu, more or fewer
APPROVE, DENY = "Approve", "Deny"
WINDOW_S = 3600
_LOCK = threading.Lock()


def _path(root) -> Path:
    return Path(root) / ".agent_control" / "browser-owner-steps.json"


def _load(root) -> dict:
    try:
        saved = json.loads(_path(root).read_text(encoding="utf-8"))
        return saved if isinstance(saved["asks"], dict) else {"asks": {}}
    except (OSError, ValueError, KeyError, TypeError):
        return {"asks": {}}


def _save(root, state) -> None:
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    temp.replace(path)


def plain(words) -> str:
    """Words as the person sees them: no-break spaces, invisible characters and split accents don't hide a button's order."""
    seen = "".join(ch for ch in unicodedata.normalize("NFKC", str(words or "")) if unicodedata.category(ch) != "Cf")
    return " ".join(seen.split())


def _says(element: dict | None) -> list[str]:
    return [said for key in ("label", "name", "text", "title", "ariaLabel") if (said := plain((element or {}).get(key)))]


def words_of(element: dict | None) -> str:
    """What the control says about itself: its label, accessible name, text and title (never a typed value)."""
    return " ".join(_says(element))


def _form_key(row: dict | None):
    form = (row or {}).get("form")
    return (form.get("action"), form.get("method"), form.get("name")) if isinstance(form, dict) else None


def _deletes(row: dict | None) -> bool:
    """A control that deletes. A link says little else ("Delete account", "Yes, delete it", "Konto löschen"); "How to delete
    your account" is something to read."""
    words = words_of(row)
    if _BASKET.search(words):
        return False
    if (row or {}).get("role") != "link":
        return bool(DELETE.search(words[:60]))
    for said in _says(row):
        found = DELETE.search(said)
        before = said[:found.start()].strip() if found else ""
        if found and (not before or _SURELY.fullmatch(before)
                      or found[0].casefold() in _AT_THE_END and found.end() == len(said) and len(before.split()) < 3):
            return True
    return False


def step_words(action: str, element: dict | None, elements=None) -> str:
    """The words that make this action a send, pay or delete step: the control's own, or for a submit its form's buttons
    (11 Dec: submit on the Wren composer's body field was not gated, because the field itself never says Send)."""
    if action not in {"click", "submit"}:
        return ""
    own = words_of(element)
    if STEP.search(own) or _deletes(element):
        return own
    if action == "submit":
        buttons = [row for row in elements or () if isinstance(row, dict) and row is not element
                   and _form_key(row) == _form_key(element) and _form_key(row) is not None
                   and (row.get("role") == "button" or str(row.get("type") or "") in {"submit", "button", "image"})]
        send = next((words_of(row) for row in buttons if STEP.search(words_of(row))), "")
        # An edit form often has a Delete next to its Save: submitting presses the form's first submit button only.
        default = next((row for row in buttons if str(row.get("type") or "submit") != "button"), None)
        return send or (words_of(default) if _deletes(default) else "")
    return ""


def _default_button(element: dict | None, elements=None) -> dict | None:
    """The button Enter in this field presses: its form's first submit button."""
    return next((row for row in elements or () if isinstance(row, dict) and _form_key(element) is not None
                 and _form_key(row) == _form_key(element) and row.get("type") in {"submit", "image"}), None)


def _plainly(harmless: re.Pattern, said: list[str], held: set) -> bool:
    """Whether all that the button says is this harmless: its label for screen readers and its visible words, and both halves
    of "Continue and book". An upload hands a form in, and an amount beside a card is money."""
    for words in said:
        if held & {"card", "savedCard", "charged"} and _MONEY.search(words) or "post" in held and re.match(r"\W*upload\b", words, re.I):
            return False
        first, *more = [part for part in _AND.split(words) if part]
        if not harmless.match(first) or any(_LIKELY.search(part) or _MEANT.search(part) for part in more):
            return False
    return bool(said)


def _net(action: str, element: dict | None, elements=None) -> tuple[str, str] | None:
    """(kind, words) when the page itself says that this press hands something in, whatever its words and its language.

    browser_dom.js notes on a button, and on a field without one, what its form or surroundings hold: ``text`` filled in,
    a ``card`` or ``password`` filled in, an empty ``cardField``, a ``savedCard``, words that something is ``charged``; ``post``
    for a form that is sent to the site."""
    if action not in {"click", "submit"} or not isinstance(element, dict):
        return None
    pressed = element if action == "click" else _default_button(element, elements)
    held = set((pressed or element).get("holds") or ()) | set(element.get("holds") or ())
    if not held:
        return None
    said = words_of(pressed)
    if said and not any(sign.isalnum() for sign in said):
        if _CLOSES.fullmatch(said):
            return None
        said = ""  # an arrow or a paper plane is no word either
    words = said or (NO_WORDS if pressed is not None else "Enter")
    # What it says of itself: its label and its visible words. A tooltip only explains it, unless it is all there is.
    parts = [part for part in _says({**pressed, "title": ""}) or _says(pressed) if any(sign.isalnum() for sign in part)] if said else []
    if _plainly(_LOOKS, parts, held):
        return None
    if "card" in held:
        return "spend", words
    if "password" in held:
        return "sign in", words
    if parts and all(_plainly(_LOOKS, [part], held) or _plainly(_ONWARD, [part], held) for part in parts) and not held >= {"charged", "post"}:
        return None
    if held & {"cardField", "savedCard", "charged"} or "post" in held and _LIKELY.search(said):
        return "spend", words
    return ("send", words) if "text" in held else None


def _step(action: str, element: dict | None, elements=None) -> tuple[str | None, str, bool]:
    """(kind, the button's words, whether its own words say so) of the step this action takes; kind None for ordinary work."""
    words = step_words(action, element, elements)
    if words:
        if not STEP.search(words):
            return "delete", words, True
        return "sign" if SIGN.search(words) else "spend" if SPEND.search(words) else "send", words, True
    if action == "click" and (element or {}).get("role") in {"button", "link", None} and SIGN_IN_WITH.search(words_of(element)):
        return "sign in", words_of(element), True
    kind, words = _net(action, element, elements) or (None, "")
    return kind, words, False


def step_of(action: str, element: dict | None, elements=None) -> str | None:
    """'send', 'spend', 'sign', 'sign in' or 'delete' when this action takes such a step (or submits a form that does), else None."""
    return _step(action, element, elements)[0]


def leads_to_step(element: dict | None) -> bool:
    """Whether going to this link's address is the same as pressing Pay, Send or Delete. The link says little else: "Pay your
    invoice" does, "How to send money abroad" is something to read."""
    if step_of("click", element) == "delete":
        return True
    for said in _says(element):
        found = STEP.search(said)
        if found and (found.start() == 0 and len(said.split()) <= 6 or len(said.split()) <= 3
                      or found.start() and _SURELY.fullmatch(said[:found.start()].strip())):
            return True
    return False


_TO = re.compile(r"^(to|recipients?|destinataires?|à|a)\b", re.I)
_SUBJECT = re.compile(r"^(subject|objet)\b", re.I)
_BODY = re.compile(r"^(message|body|corps|text|texte)\b", re.I)
_PAYEE = re.compile(r"^(payee|pay to|merchant|bénéficiaire|beneficiaire|recipient)\b", re.I)
_MONEY = re.compile(r"([£$€]\s?\d[\d,.]*|(?<!\d)(?<!\d[,.])\d[\d,.]*\s?(?:€|eur|gbp|usd))", re.I)


MESSAGE_SHOWN = 1200


def _shortened(text: str, most: int = MESSAGE_SHOWN) -> str:
    """A message as the card shows it; how much of a very long one is missing is said."""
    return text if len(text) <= most else f"{text[:most]}… (and {len(text) - most} more characters)"


def leaves_of(kind: str, words: str, host: str, element: dict | None, elements=None) -> list[dict[str, str]]:
    """What would actually leave if the person approves, read from the same form's own fields: To, Subject, the message and
    what else is filled in for a send; payee and amount for a pay. Secret fields are never read."""
    if kind in {"delete", "sign"}:
        return []
    if kind == "sign in":
        return [{"label": "Sign in to", "value": host}] if host else []
    form = _form_key(element)
    fields = [row for row in elements or () if isinstance(row, dict) and not row.get("secret")
              and row.get("role") in {"textbox", "combobox"} and str(row.get("value") or "").strip()
              and (form is None or _form_key(row) == form)]
    def field(pattern):
        row = next((row for row in fields if pattern.search(str(row.get("name") or "").strip())), None)
        return " ".join(str(row.get("value") or "").split()) if row else ""
    if kind == "spend":
        amount = (_MONEY.search(words) or _MONEY.search(" ".join(str(r.get("value") or "") for r in fields)) or [None])[0]
        return [item for item in ({"label": "Pay to", "value": field(_PAYEE) or host},
                                  {"label": "Amount", "value": amount or ""}) if item["value"]]
    known = [item for item in ({"label": "To", "value": field(_TO)}, {"label": "Subject", "value": field(_SUBJECT)},
                               {"label": "Message", "value": _shortened(field(_BODY))}) if item["value"]]
    if form is not None or not known:  # what the page calls something else, in any language, goes out as well
        for row in fields:
            name = plain(row.get("name") or row.get("placeholder") or row.get("inputName"))
            if len(known) < 4 and not row.get("readOnly") and not any(pattern.search(name) for pattern in (_TO, _SUBJECT, _BODY)):
                label = name[:36] or "Text"
                same = sum(item["label"].startswith(label) for item in known)
                known.append({"label": f"{label} {same + 1}" if same else label, "value": _shortened(" ".join(str(row["value"]).split())), "other": "yes"})
    return known


# What a send or a payment is about, whatever the page calls the field. Short words count only at the start of its name.
_ABOUT = re.compile(
    r"^(?:to|cc|bcc|cci|a|à|an|al|para|von|from)\b|subject|objet|betreff|asunto|oggetto|assunto|message|nachricht|mensaje|messaggio|mensagem"
    r"|\b(?:body|corps|text|texte|testo|texto|comment|caption|post|note|reply)\b|recipient|destinat|empfänger|payee|beneficiar|bénéficiaire|merchant"
    r"|amount|montant|betrag|importe|importo|valor|\b(?:sum|somme|summe|total|price|prix|preis|precio|prezzo|quantity|qty)\b|\biban\b|\bbic\b"
    r"|account|compte|konto|cuenta|conto|sort.?code|reference|référence|card|address|adresse|dirección|indirizzo|endereço|e-?mail|phone|recurring", re.I)
_TYPED = frozenset({"textbox", "searchbox", "combobox", "spinbutton", "listbox"})
_TICKED = frozenset({"checkbox", "radio", "switch"})


def _which(words: str | None, element: dict | None, elements=None) -> int:
    """Which of the page's controls with these words is pressed: a list has a "Delete" or "Buy now" on every row. A submit
    presses its form's button, so Enter in a field and a click on that button are the same press."""
    same = [row for row in elements or () if isinstance(row, dict) and " ".join(words_of(row).split())[:120] == words]
    pressed = next((row for row in same if row is element or element and row.get("id") and row["id"] == element.get("id")), None) \
        or next((row for row in same if _form_key(row) == _form_key(element)), None)
    return next((at for at, row in enumerate(same) if row is pressed), -1)


def _agreed(kind: str, leaves: list[dict[str, str]], element: dict | None, elements=None, *, words: str | None = None, url: str = "") -> dict[str, str]:
    """What an Approve covers, as two fingerprints (the words themselves are not stored).

    ``card`` is what the card showed, which of the controls with these words it was, and every field that says to whom, what
    or how much: it always has to match. ``all`` adds the page's address and its other fields. It has to match only once the
    agent did something else on the page (``_moved``) or presses it in another tab: a page that changes a clock, a token or a
    suggestion by itself never brings a new card. It is empty when the page does not show enough to compare, such as who gets a
    message (a messenger's open chat, recipients shown as chips): then the agent's other steps bring a new card."""
    form = _form_key(element)
    needed = {"spend": "Amount", "send": "To"}.get(kind)
    about, others, unseen = [], [url], not any(leaf["label"] == needed for leaf in leaves)
    for row in elements or ():
        if not isinstance(row, dict) or row.get("secret"):
            continue
        name = plain(" ".join(str(row.get(key) or "") for key in ("name", "placeholder", "inputName")))
        if row.get("role") not in _TYPED and row.get("role") not in _TICKED:
            others.append([re.sub(r"\d+", "0", name), bool(row.get("selected"))])  # a chip or a chosen row, without the time beside it
            continue
        if form is not None and _form_key(row) != form:
            # A rich text box names no form and shows no value, so its words can't be compared.
            unseen = unseen or row.get("role") in {"textbox", "combobox", "spinbutton"} and row.get("value") is None
            if row.get("role") in _TYPED and not row.get("readOnly"):
                others.append([name, " ".join(str(row.get("value") or "").split())])  # a page may keep a field outside its form
            continue
        if row.get("role") in _TICKED:
            others.append([name, bool(row.get("checked"))])
            unseen = unseen or row.get("checked") is None  # a page's own kind of tick box does not say
        elif row.get("role") in _TYPED:
            value = " ".join(str(row.get("value") or "").split())
            unseen = unseen or row.get("value") is None or bool(row.get("valueTruncated"))
            said = [plain(row.get(key)) for key in ("name", "placeholder", "inputName")]
            if any(_ABOUT.search(words) for words in said):
                about.append([name, value])
            elif not row.get("readOnly"):
                others.append([name, value])
    digest = lambda *what: hashlib.sha256(json.dumps(what, ensure_ascii=False).encode("utf-8")).hexdigest()  # noqa: E731
    # A field Neyvia has no word for may be a clock: it counts with ``all``, and here only when the card showed nothing else.
    told = [leaf for leaf in leaves if not leaf.get("other")] or leaves
    shown = [told, about, _which(words, element, elements) if words is not None else -1]
    return {"card": digest(*shown), "all": "" if unseen else digest(*shown, others)}


def _moved(root, host: str | None = None) -> None:
    """The agent did something else on a site (None: somewhere) after it asked there: what it asked about may be different now."""
    from .browser_site_policy import current_chat
    chat = current_chat() or ""
    with _LOCK:
        state = _load(root)
        waiting = [ask for key, ask in state["asks"].items() if not ask.get("used") and not ask.get("moved")
                   and key.startswith(chat + "|" + (host.lower() + "|" if host is not None else ""))]
        for ask in waiting:
            ask["moved"] = True
        if waiting:
            _save(root, state)


def approve_label(kind: str, leaves: list[dict[str, str]]) -> str:
    """The Approve button names the effect: "Approve: send to Gran", "Approve: pay £34.40"."""
    got = {item["label"]: item["value"] for item in leaves}
    if kind in {"delete", "sign", "sign in"}:
        return f"{APPROVE}: {kind}"
    if kind == "spend":
        return f"{APPROVE}: pay {got['Amount']}" if got.get("Amount") else APPROVE
    to = got.get("To", "")
    name = re.sub(r"(?:(?<!\s)\s+)?<[^>]*>", "", to[:2000]).strip() or to
    return f"{APPROVE}: send to {name[:60]}" if name else APPROVE


def _key(chat: str, host: str, words: str) -> str:
    return "|".join((chat, host.lower(), " ".join(words.casefold().split())[:120]))


def _refusal(code: str, message: str):
    """An owner_step error raised before the press: the action ledgers record it as refused, not uncertain, so the
    agent's same actionId runs once Paul approves."""
    from .neyvia_browser import BrowserError
    error = BrowserError(code, message)
    error.before_effect = True
    return error


def gate(root, *, tab: dict, args: dict, element: dict | None, owner: bool, elements=None, signed_in: bool = False) -> None:
    """Let the action through, or ask the person once in the chat and raise ``owner_step``. ``signed_in``: an agent
    filled one of the sign-ins they saved for agents on this page."""
    if owner:
        return
    action = str(args.get("action") or "")
    if action == "key" and str(args.get("value") or "") in {"Enter", "Return", "NumpadEnter"}:
        # Enter presses the control that has focus, or its form's button
        action = "click" if (element or {}).get("role") in {"button", "link"} else "submit"
    elif action == "key" and str(args.get("value") or "") in {" ", "Space", "Spacebar"} and (element or {}).get("role") == "button":
        action = "click"
    kind, words, by_words = _step(action, element, elements)
    if signed_in and kind == "sign in" and not by_words:
        kind = None
    from .browser_site_policy import current_chat, is_this_pc, site_of, _current_app
    from .neyvia_browser import BrowserError
    chat = current_chat() or ""
    try:
        host = site_of(tab.get("url") or "")[0]
    except ValueError:
        host = str(tab.get("url") or "")
    # The agent's own pages on this PC: trying their Delete button and their forms is its work, unless the page itself says Send or
    # Pay, shows a card, or hides what the button does.
    if not kind or is_this_pc(host) and (kind == "delete" or not by_words and kind != "spend" and words != NO_WORDS):
        if action != "scroll":
            _moved(root, host)
        return
    words = " ".join(words.split())[:120]
    key = _key(chat, host, words)
    leaves = leaves_of(kind, words, host, element, elements)
    agreed, changed = _agreed(kind, leaves, element, elements, words="" if words == NO_WORDS else words, url=str(tab.get("url") or "")), False
    pressing, last = f"Pressing {words}" if words == NO_WORDS else f'Pressing "{words}"', ""
    from .agent_questions import list_questions, request_question
    from .plain_answers import is_button, plain_answer, quoted
    with _LOCK:
        state = _load(root)
        ask = state["asks"].get(key)
        if ask:
            row = next((q for q in list_questions(root, pending_only=False) if q.get("questionId") == ask.get("questionId")), None)
            answer = str((row or {}).get("answer") or "").strip()
            # The card's own Approve button or a plain yes. "Approve nothing yet" is neither, so they are asked again.
            yes = is_button(answer, *(row or {}).get("options", [])[:1], APPROVE) or plain_answer(answer) == "yes"
            if row and row.get("status") == "answered" and not yes and "(Neyvia answered" not in answer:
                last = f" Their last answer was \"{quoted(answer)}\", which is not a yes: do what they say there first."
            if row and row.get("status") == "answered" and yes and time.time() - float(ask.get("at") or 0) < WINDOW_S \
                    and not ask.get("used"):
                said = ask.get("agreed") or {}
                stayed = not ask.get("moved") and ask.get("tab") == tab.get("id")
                if said.get("card") == agreed["card"] and (stayed or said.get("all") and said["all"] == agreed["all"]):
                    ask["used"] = time.time()  # one press per Approve
                    for other in state["asks"].values():  # and this press may change what the agent's other questions were about
                        if other is not ask and not other.get("used"):
                            other["moved"] = True
                    _save(root, state)
                    return
                changed = True  # their yes was for what the card showed then
            if row and row.get("status") == "pending":
                error = _refusal("owner_step", f"{pressing} on {host} waits for the person's answer in the chat"
                                     f" ({ask['questionId']}). End your turn now; continue when they answer.")
                error.receipt = {"ownerStep": {"kind": kind, "host": host, "button": words, "questionId": ask["questionId"]}}
                raise error
        if not chat:
            raise _refusal("owner_step", f"{pressing} on {host} is the person's step, and this call isn't tied to a"
                               " chat Neyvia can ask in. Ask them in your reply.")
        app = "claude-code" if chat.startswith("external:claude-code:") else _current_app()
        app = {"claude-code": "Claude Code", "codex": "Codex", "neyvia": "Neyvia", "antigravity": "Gemini"}.get(app, app) or "The agent"
        what, done, why = {"spend": ("pay", "paid", "spending money"), "delete": ("delete", "deleted", "deleting something"),
                           "sign": ("sign", "signed", "signing something"), "sign in": ("sign-in", "signed in", "signing in")}.get(
            kind, ("send", "sent", "sending to other people"))
        name = words if words == NO_WORDS else f'"{words}"'
        question = f"Press {name} on {host}?"
        context = ("The page may say something else since you approved this, so nothing was " + done + " and you are asked again. " if changed else "") + (
                   f"The agent reached the {what} step and stopped: nothing is {done} until you approve." if by_words else
                   "This button shows only a picture, so Neyvia cannot tell what it does. Pressing it may hand in what is filled in on the page."
                   if words == NO_WORDS else
                   "This press may charge a card or book something: the page has a card field, shows a saved card or says that something is charged."
                   if kind == "spend" else "This press may sign in with the password that is filled in on the page." if kind == "sign in" else
                   "This press hands in what is filled in on the page.") + (
                   f" Approve lets the agent press {'it' if words == NO_WORDS else name} once; Deny keeps it from doing so.")
        try:
            row = request_question(root, chat, question, [approve_label(kind, leaves), DENY], context, conversation_id=chat,
                                   title=f"{app} needs your approval", across_turns=True, leaves=leaves)
        except ValueError as exc:
            raise _refusal("owner_step", f"{pressing} on {host} is the person's step, and they already have a question"
                               f" open in this chat ({exc}). End your turn and wait for their answer.") from exc
        state["asks"][key] = {"questionId": row["questionId"], "at": time.time(), "kind": kind, "agreed": agreed, "tab": tab.get("id")}
        state["asks"] = dict(sorted(state["asks"].items(), key=lambda item: item[1].get("at", 0))[-200:])
        _save(root, state)
    error = _refusal("owner_step", f"{pressing} on {host} is the person's step ({why}).{last}"
                         f" Neyvia asked them in the chat ({row['questionId']}). End your turn now; continue when they answer."
                         " Once they approve, press it before you do anything else on the page: a changed page is asked about again.")
    error.receipt = {"ownerStep": {"kind": kind, "host": host, "button": words, "questionId": row["questionId"]}}
    raise error


RUN, DONT = "Allow in this chat", "Don't allow"


def only_the_person(options) -> bool:
    """Whether a question's buttons are one of this file's own: a send, payment, delete or the agent's own scripts. Nothing
    answers these for the person, whatever they let Neyvia answer while they are away."""
    options = [str(option) for option in options or ()]
    return options == [RUN, DONT] or len(options) == 2 and options[1] == DENY and options[0].split(":")[0] == APPROVE


def script_gate(root, url: str) -> None:
    """An agent's own page script can press or send anything without a button, so outside this PC's own pages the person
    is asked once per chat and site, in every permission mode. Their answer holds for that chat."""
    from .browser_site_policy import current_chat, is_this_pc, site_of
    host = site_of(url)[0]
    _moved(root, host)  # a script changes a form without a trace
    if is_this_pc(host):
        return
    chat = current_chat() or ""
    if not chat:
        raise _refusal("owner_step", f"Running your own script on {host} needs the person's OK, and this call isn't tied to a chat"
                           " Neyvia can ask in. Use browser.action, or ask them in your reply.")
    from .agent_questions import list_questions, request_question
    from .plain_answers import is_button, plain_answer, quoted
    key, said = _key(chat, host, ""), ""
    with _LOCK:
        state = _load(root)
        scripts = state.setdefault("scripts", {})
        ask = scripts.get(key) or {}
        if ask and "allowed" not in ask:
            row = next((q for q in list_questions(root, pending_only=False) if q.get("questionId") == ask.get("questionId")), None) or {}
            if row.get("status") == "answered":
                answer = str(row.get("answer") or "").strip()
                if is_button(answer, RUN, DONT) or plain_answer(answer):
                    ask["allowed"] = is_button(answer, RUN) or plain_answer(answer) == "yes"
                    _save(root, state)
                else:  # neither a yes nor a no, or not the person's answer: ask them
                    ask = {}
                    said = "" if "(Neyvia answered" in answer else (
                        f" Their last answer was \"{quoted(answer)}\", which is neither a yes nor a no: do what they say there first.")
            elif row.get("status") != "pending":
                ask = {}  # taken back or gone: ask again
        if ask.get("allowed"):
            return
        if "allowed" in ask:
            raise _refusal("owner_step", f"The person said not to run your own scripts on {host} in this chat. Use browser.observe,"
                               " browser.dom and browser.action there instead.")
        if not ask:
            context = (f"The agent wants to run its own script on {host}. A script can do anything you can do on that page while you"
                       " are signed in, also pay, send or delete, without a separate question. Without it the agent can still read the"
                       " page and press its buttons, and asks you before those steps.")
            try:
                row = request_question(root, chat, f"Let the agent run its own scripts on {host}?", [RUN, DONT], context,
                                       conversation_id=chat, across_turns=True)
            except ValueError as exc:
                raise _refusal("owner_step", f"Running your own script on {host} needs the person's OK, and they already have a question"
                                   f" open in this chat ({exc}). End your turn and wait for their answer.") from exc
            ask = scripts[key] = {"questionId": row["questionId"], "at": time.time()}
            state["scripts"] = dict(sorted(scripts.items(), key=lambda item: item[1].get("at", 0))[-200:])
            _save(root, state)
    error = _refusal("owner_step", f"Running your own script on {host} needs the person's OK.{said} Neyvia asked them in the chat ({ask['questionId']})."
                         " End your turn now and continue when they answer, or go on with browser.action.")
    error.receipt = {"ownerStep": {"kind": "script", "host": host, "questionId": ask["questionId"]}}
    raise error


def checks() -> dict[str, bool]:
    """Contracts: the words that stop, the words that don't."""
    stop = all(step_of("click", {"label": label}) for label in ("Send", "Envoyer", "Pay £18.40", "Place order", "Buy now", "Submit payment", "Confirm order",
        "Complete booking", "Zahlungspflichtig buchen", "Sign document", "Betalen", "Wyślij", "Оплатить", "送信", "支付",
        "Transfer €500", "Bezahlen", "Senden", "Comprar", "Enviar", "Acquista", "Invia", "Commander", "Valider le paiement", "Fazer pedido"))
    spend = step_of("click", {"label": "Pay £18.40"}) == "spend" and step_of("submit", {"text": "Send"}) == "send"
    delete = all(step_of("click", {"label": label}) == "delete" for label in ("Delete", "Delete account", "Empty trash", "Supprimer", "Löschen", "Eliminar"))
    pass_through = not any(step_of(action, {"label": label}) for action, label in (
        ("click", "Search"), ("click", "Add to basket"), ("fill", "Send"), ("click", "Sender"), ("click", "Compose"),
        ("click", "Sent"), ("click", "Checkout"), ("click", "Confirm"), ("click", "Reply"), ("click", "Ordina per prezzo"),
        ("click", "Zahlen und Fakten"), ("click", "Remove from basket"), ("click", "Supprimer du panier"), ("click", "Deleted items")))
    # The card says what would leave, and Approve names the effect (11 Dec review: "2 options · affects the chat" told
    # Paul nothing he could decide on). A password field is never read.
    page = [{"role": "textbox", "name": "To", "value": "Gran <mamie@wren.localhost>"},
            {"role": "textbox", "name": "Subject", "value": "Dimanche"},
            {"role": "textbox", "name": "Message", "value": "Bonjour Gran,\n\nNous serons 6 dimanche."},
            {"role": "textbox", "name": "Password", "value": "[redacted]", "secret": True},
            {"role": "button", "name": "Send"}]
    sent = leaves_of("send", "Send", "wren.localhost", page[-1], page)
    paid = leaves_of("spend", "Pay £34.40", "shop.localhost", {"name": "Pay £34.40"}, [])
    says = (sent == [{"label": "To", "value": "Gran <mamie@wren.localhost>"}, {"label": "Subject", "value": "Dimanche"},
                     {"label": "Message", "value": "Bonjour Gran, Nous serons 6 dimanche."}]
            and approve_label("send", sent) == "Approve: send to Gran"
            and paid == [{"label": "Pay to", "value": "shop.localhost"}, {"label": "Amount", "value": "£34.40"}]
            and approve_label("spend", paid) == "Approve: pay £34.40" and approve_label("send", []) == APPROVE)
    return {"send_and_pay_buttons_stop": stop, "spend_named_apart_from_send": spend, "delete_buttons_stop": delete, "ordinary_controls_pass": pass_through,
            "owner_card_says_what_leaves": says}
