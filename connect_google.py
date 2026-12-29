"""One-time setup: stores your Gmail app password and private calendar link in Windows Credential Manager."""
import getpass
import imaplib
import urllib.request

import keyring

SERVICE = "Jarvis Laptop"


def main():
    print("Connect Jarvis to your Gmail and Google Calendar\n" + "=" * 48)
    print("What you paste stays hidden, and is saved in Windows Credential Manager on this laptop only.")
    print("To disconnect everything, type  forget  now. Otherwise press Enter.")
    if input("> ").strip().lower() == "forget":
        for n in ("gmail_user", "gmail_password", "calendar"):
            try:
                keyring.delete_password(SERVICE, n)
            except keyring.errors.PasswordDeleteError:
                pass
        print("Forgotten. Also delete the app password at myaccount.google.com/apppasswords")
        return
    print("\n1) GMAIL. Make an app password at  myaccount.google.com/apppasswords  (needs 2-Step Verification).")
    user = input("Gmail address (Enter to skip): ").strip()
    if user:
        pw = getpass.getpass("16-letter app password (right-click to paste, it stays hidden): ").replace(" ", "")
        try:
            box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=20)
            box.login(user, pw)
            box.logout()
            keyring.set_password(SERVICE, "gmail_user", user)
            keyring.set_password(SERVICE, "gmail_password", pw)
            print("Gmail connected.")
        except Exception as e:
            print("Gmail didn't accept that, so nothing was saved:", str(e)[:120])
    print("\n2) CALENDAR. On a computer: calendar.google.com > Settings > your calendar >")
    print("   Integrate calendar > copy 'Secret address in iCal format'.")
    link = getpass.getpass("Paste it (hidden), or Enter to skip: ").strip()
    if link:
        try:
            if not link.startswith("https://calendar.google.com/"):
                raise ValueError("it should start with https://calendar.google.com/")
            if b"BEGIN:VCALENDAR" not in urllib.request.urlopen(link, timeout=15).read(200):
                raise ValueError("that isn't a calendar link")
            keyring.set_password(SERVICE, "calendar", link)
            print("Calendar connected.")
        except Exception as e:
            print("That didn't work, so nothing was saved:", str(e).replace(link, "the link")[:120])
    print('\nDone. Try: "Jarvis" ... "good evening".')


if __name__ == "__main__":
    main()
