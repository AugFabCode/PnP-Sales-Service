"""Configure already owned/verified numbers. Dry run by default; never buys a number."""
import argparse
import os
import re
import sys
import httpx

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true",help="Actually change the Voice URL")
    parser.add_argument("--replace-existing",action="store_true",help="Allow replacing a different configured Voice URL")
    args=parser.parse_args()
    sid=os.environ["TWILIO_ACCOUNT_SID"]; token=os.environ["TWILIO_AUTH_TOKEN"]
    domain=os.environ["PNP_DOMAIN"]
    if not re.fullmatch(r"AC[a-fA-F0-9]{32}",sid) or not re.fullmatch(r"[a-zA-Z0-9.-]+",domain):
        raise SystemExit("Invalid account SID or hostname")
    numbers=[n.strip() for n in os.environ["TWILIO_NUMBER_POOL"].split(",") if n.strip()]
    if not numbers or any(not re.fullmatch(r"\+[1-9]\d{6,14}",n) for n in numbers):raise SystemExit("Pool must contain valid E.164 numbers")
    target=f"https://{domain}/webhooks/twilio/voice"
    base=f"https://api.twilio.com/2010-04-01/Accounts/{sid}/IncomingPhoneNumbers"
    with httpx.Client(auth=(sid,token),timeout=20,follow_redirects=False) as client:
        records=[]
        for number in numbers:
            r=client.get(base+".json",params={"PhoneNumber":number});r.raise_for_status()
            matches=[n for n in r.json()["incoming_phone_numbers"] if n["phone_number"]==number]
            if len(matches)!=1:raise SystemExit(f"Number not uniquely owned by account: {number}")
            item=matches[0]
            if not item.get("capabilities",{}).get("voice"):raise SystemExit(f"No voice capability: {number}")
            if item.get("trunk_sid") or item.get("voice_application_sid"):raise SystemExit(f"Number has SIP trunk or voice app: {number}; resolve manually.")
            previous=item.get("voice_url") or ""
            if previous and previous!=target and not args.replace_existing:raise SystemExit(f"{number} already routes elsewhere. Inspect existing configuration; explicit --replace-existing required.")
            records.append(item)
        for item in records:
            print(f"{item['phone_number']} -> {target} ({'apply' if args.apply else 'dry run'})")
            if args.apply:
                r=client.post(base+"/"+item["sid"]+".json",data={"VoiceUrl":target,"VoiceMethod":"POST"});r.raise_for_status()
                if r.json().get("voice_url")!=target:raise SystemExit("Provider did not confirm desired URL")
if __name__=="__main__":
    try:main()
    except httpx.HTTPError as e:
        print("Twilio request failed; inspect account and number configuration.",file=sys.stderr)
        raise SystemExit(1) from e
