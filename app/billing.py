"""Cent-exact checkout rules shared by browser and telephone."""
from .catalog import money

def bill(cart,tenant):
    subtotal=sum(i["quantity"]*i["price_cents"] for i in cart)
    minimum=tenant.get("minimum_order_cents",0)
    threshold=tenant.get("free_shipping_from_cents")
    fee=tenant.get("shipping_fee_cents",0)
    shipping=0 if threshold is not None and subtotal>=threshold else fee
    return {"subtotal_cents":subtotal,"shipping_cents":shipping,"total_cents":subtotal+shipping,
            "minimum_order_cents":minimum,"free_shipping_from_cents":threshold,"shipping_fee_cents":fee}

def minimum_message(quote):
    if quote["subtotal_cents"]>=quote["minimum_order_cents"]:return None
    return ("Der Mindestbestellwert beträgt "+money(quote["minimum_order_cents"])+
            ". Ihr Warenwert beträgt "+money(quote["subtotal_cents"])+
            ". Es fehlen "+money(quote["minimum_order_cents"]-quote["subtotal_cents"])+
            ". Bitte nennen Sie weitere Produkte oder sagen Sie Bestellung abbrechen.")

def bill_message(quote):
    text=f'Warenwert: {money(quote["subtotal_cents"])}. Versandkosten: {money(quote["shipping_cents"])}. Gesamtbetrag: {money(quote["total_cents"])} inklusive MwSt.'
    if quote["minimum_order_cents"]:
        text+=" Mindestbestellwert: "+money(quote["minimum_order_cents"])+"."
    threshold=quote["free_shipping_from_cents"]
    if threshold is not None:
        if quote["shipping_cents"]:
            text+=" Kostenloser Versand ab "+money(threshold)+" Warenwert."
        elif quote["subtotal_cents"]>=threshold:
            text+=" Der Versand ist kostenfrei."
    return text

def shipping_policy(tenant):
    text=tenant.get("delivery_info","").strip()
    if text:text+=" "
    fee=tenant.get("shipping_fee_cents",0)
    threshold=tenant.get("free_shipping_from_cents")
    if not fee or threshold==0:text+="Die Versandkosten betragen 0,00 Euro."
    elif threshold is not None:
        text+="Kostenloser Versand ab "+money(threshold)+" Warenwert inklusive MwSt. Darunter beträgt die Versandkostenpauschale "+money(fee)+" inklusive MwSt."
    else:text+="Die Versandkostenpauschale beträgt "+money(fee)+" inklusive MwSt."
    minimum=tenant.get("minimum_order_cents",0)
    text+=" Der Mindestbestellwert beträgt "+money(minimum)+"." if minimum else " Es gibt keinen Mindestbestellwert."
    return text
