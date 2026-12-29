"""College helper: deadlines and exams, timetable, attendance, study timer and quizzes. All saved on this laptop."""
import datetime as dt
import json
import math
import re
import threading
from pathlib import Path

import me

FILE = Path(__file__).with_name("student.json")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
WORK = r"assignment|record|project|homework|exam|test|quiz|viva|lab|seminar|presentation|submission|report|internal|course"
_M = "|".join(f"{m}|{m[:3]}" for m in MONTHS)


def parse_date(text, today):
    """Finds a day in words. Returns (date, rest of the words) or None."""
    def got(m, d):
        rest = (text[:m.start()] + " " + text[m.end():])
        return d, " ".join(rest.split())
    lead = r"(?:(?:due|is|by|on|for|before) )*"
    if m := re.search(rf"\b{lead}(day after tomorrow|tomorrow|today|tonight)\b", text):
        return got(m, today + dt.timedelta(days={"tomorrow": 1, "day after tomorrow": 2}.get(m.group(1), 0)))
    if m := re.search(rf"\b{lead}(?:in|after) (\d+|a|one|two|three) (day|week)s?\b", text):
        n = {"a": 1, "one": 1, "two": 2, "three": 3}.get(m.group(1)) or int(m.group(1))
        return got(m, today + dt.timedelta(days=n * (7 if m.group(2) == "week" else 1)))
    for pat, d_i, m_i in ((rf"\b{lead}(?:the )?(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({_M})\b", 1, 2),
                          (rf"\b{lead}({_M}) (\d{{1,2}})(?:st|nd|rd|th)?\b", 2, 1)):
        if m := re.search(pat, text):
            month = next(i for i, x in enumerate(MONTHS, 1) if x.startswith(m.group(m_i)[:3]))
            try:
                d = dt.date(today.year, month, int(m.group(d_i)))
                return got(m, d if d >= today else d.replace(year=today.year + 1))
            except ValueError:
                return None
    if m := re.search(rf"\b{lead}(next |this )?({'|'.join(DAYS)})\b", text):
        ahead = (DAYS.index(m.group(2)) - today.weekday()) % 7 or 7
        return got(m, today + dt.timedelta(days=ahead))
    return None


def in_days(d, today):
    n = (d - today).days
    return ("today" if n == 0 else "tomorrow" if n == 1 else f"{-n} day{'s' if n < -1 else ''} late" if n < 0
            else f"in {n} days, on {d.strftime('%A') if n < 7 else d.strftime('%d %B').lstrip('0')}")


class Student:
    def __init__(self, cfg, announce, ask):
        self.cfg, self.announce, self.ask = cfg, announce, ask
        self.lock = threading.Lock()
        self.data = {"due": [], "timetable": {}, "attendance": {}, "study": {}}
        try:
            self.data.update(json.loads(FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        self.timer = None  # (threading.Timer, started, minutes)
        self.quiz = None   # {"topic", "question", "number", "expires"}

    def _save(self):
        with self.lock:
            tmp = FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(FILE)

    # ------------------------------------------------------------ deadlines
    def due_text(self, within=60):
        today = dt.date.today()
        items = sorted((dt.date.fromisoformat(x["date"]), x["what"]) for x in self.data["due"])
        items = [(d, w) for d, w in items if (d - today).days <= within]
        return "" if not items else "Coming up: " + ". ".join(f"{w}, {in_days(d, today)}" for d, w in items[:6]) + "."

    # ------------------------------------------------------------ timetable
    def classes_text(self, day, name):
        got = self.data["timetable"].get(DAYS[day.weekday()], [])
        return "" if not got else f"Classes {name}: " + ", ".join(f"{c['what']} at {c['time']}" if c["time"] else c["what"] for c in got) + "."

    # ------------------------------------------------------------ attendance
    def _subject(self, name):
        name = re.sub(r"^(?:my|the)\s+|\s+(?:class|period|lecture|lab class)$", "", name.strip())
        return next((s for s in self.data["attendance"] if s == name or s.startswith(name) or name.startswith(s)), name)

    def attendance_line(self, s):
        a, t = self.data["attendance"][s]
        need = float(self.cfg.get("attendance_min", 75)) / 100
        line = f"{s} {round(100 * a / t) if t else 0} percent, {a} of {t}"
        if t and a / t >= need:
            spare = int(math.floor(a / need - t + 1e-9))
            return line + (f", you can miss {spare} more" if spare else ", don't miss the next one")
        return line + f", attend the next {math.ceil((need * t - a) / (1 - need) - 1e-9)} to reach {round(need * 100)}"

    # ------------------------------------------------------------ study timer
    def start_timer(self, minutes):
        self.stop_timer()
        begun = dt.datetime.now()

        def finish():
            self.timer = None
            self._log(minutes)
            self.announce(f"{minutes} minutes done. Well done{me.comma()}. Take a 5 minute break.")
        t = threading.Timer(minutes * 60, finish)
        t.daemon = True
        t.start()
        self.timer = (t, begun, minutes)

    def stop_timer(self):
        if not self.timer:
            return 0
        t, begun, _ = self.timer
        t.cancel()
        self.timer = None
        done = int((dt.datetime.now() - begun).total_seconds() // 60)
        self._log(done)
        return done

    def _log(self, minutes):
        if minutes > 0:
            k = dt.date.today().isoformat()
            self.data["study"][k] = self.data["study"].get(k, 0) + minutes
            self._save()

    # ------------------------------------------------------------ quiz
    def _question(self, topic, asked):
        q = self.ask(f"Ask one short exam-style question about {topic} for an Indian engineering college student. "
                     f"{'Do not repeat: ' + ' | '.join(asked) + '. ' if asked else ''}Give only the question, no answer.")
        q = q.strip()
        return q if q.endswith("?") else q.rstrip(".") + "?"

    def quiz_answer(self, answer):
        z = self.quiz
        mark = self.ask(f"Question: {z['asked'][-1]}\nStudent's spoken answer: {answer}\n"
                        "Say whether it is right, partly right or wrong, then give the correct answer in one or two short sentences. Don't ask anything.")
        mark = mark.strip().rstrip("?")
        if len(z["asked"]) >= 3:
            self.quiz = None
            return f"{mark} That's three questions, good work."
        z["asked"].append(self._question(z["topic"], z["asked"]))
        z["expires"] = dt.datetime.now() + dt.timedelta(minutes=3)
        return f"{mark} Next question. {z['asked'][-1]}"

    # ------------------------------------------------------------ commands
    def briefing(self):
        now = dt.datetime.now()
        day, name = (now.date(), "today") if now.hour < 14 else (now.date() + dt.timedelta(days=1), "tomorrow")
        low = [s for s, (a, t) in self.data["attendance"].items() if t and 100 * a / t < float(self.cfg.get("attendance_min", 75))]
        return [x for x in (self.classes_text(day, name), self.due_text(7),
                            f"Low attendance in {', '.join(low)}." if low else "") if x]

    def handle(self, t):
        """t is lower case with the wake word removed. Returns a reply, or None if it isn't for this helper."""
        today = dt.date.today()
        if self.quiz:
            if dt.datetime.now() > self.quiz["expires"]:
                self.quiz = None
            elif re.fullmatch(r"(stop|end|quit|cancel|exit)( the)?( quiz)?|enough", t):
                self.quiz = None
                return "Okay, quiz over."
            else:
                try:
                    return self.quiz_answer(t)
                except Exception as e:
                    self.quiz = None
                    print("Quiz problem:", e)
                    return "The quiz stopped because Ollama didn't answer."
        if m := re.fullmatch(r"(?:quiz|test|question) me (?:on|about|in) (.+)", t):
            try:
                topic = m.group(1)
                q = self._question(topic, [])
                self.quiz = {"topic": topic, "asked": [q], "expires": dt.datetime.now() + dt.timedelta(minutes=3)}
                return f"Three questions on {topic}. {q}"
            except Exception as e:
                print("Quiz problem:", e)
                return "I need Ollama running for a quiz."
        if m := re.fullmatch(r"explain (.+?)(?: (?:simply|to me|in simple words|like i'm (?:five|5)))*", t):
            try:
                return self.ask(f"Explain {m.group(1)} to a first-time college learner in at most four short sentences, with one everyday example.")
            except Exception as e:
                print("Explain problem:", e)
                return None

        # study timer
        if m := re.fullmatch(r"(?:start )?(?:a |the |my )?(?:study|focus|pomodoro)(?: (?:timer|session|mode))?(?: (?:for|of))?(?: (\d+|an|one) ?(minutes?|mins?|hours?))?", t):
            if t not in ("study", "focus"):
                n = 25 if not m.group(1) else (1 if m.group(1) in ("an", "one") else int(m.group(1))) * (60 if m.group(2).startswith("h") else 1)
                if not 1 <= n <= 240:
                    return "Choose between 1 minute and 4 hours."
                self.start_timer(n)
                return f"Study timer started for {n} minutes. Put your phone away{me.comma()}."
        if re.fullmatch(r"(?:stop|end|cancel)(?: the| my)? (?:study|focus|pomodoro)(?: (?:timer|session|mode))?", t):
            running = self.timer is not None
            n = self.stop_timer()
            return f"Stopped. You studied {n} minutes." if running else "No study timer is running."
        if re.fullmatch(r"how (?:much|long) (?:did|have) i stud(?:y|ied)(?: (?:today|this week))?", t):
            week = sum(v for k, v in self.data["study"].items() if (today - dt.date.fromisoformat(k)).days < 7)
            return f"{self.data['study'].get(today.isoformat(), 0)} minutes today, and {week} in the last 7 days."

        # attendance
        if m := re.fullmatch(r"(?:my |the )?(.+?) attendance is (\d+) (?:out of|of|by|/) (\d+)|set (?:my )?(.+?) attendance (?:to|as) (\d+) (?:out of|of|by|/) (\d+)", t):
            g = [x for x in m.groups() if x]
            a, n = int(g[1]), int(g[2])
            if a > n or n == 0:
                return "That doesn't add up. Say it like: maths attendance is 18 out of 24."
            s = self._subject(g[0])
            self.data["attendance"][s] = [a, n]
            self._save()
            return "Saved. " + self.attendance_line(s) + "."
        if m := re.fullmatch(r"i (?:have )?(attended|went to|missed|skipped|bunked) (?:the |my |today's )?(.+?)(?: (?:class|period|lecture))?(?: today)?", t):
            s = self._subject(m.group(2))
            there = m.group(1) in ("attended", "went to")
            # Only for subjects it knows, unless "class" was said, so "I missed my bus" isn't saved.
            if s in self.data["attendance"] or re.search(r"\b(class|period|lecture)\b", t):
                a, n = self.data["attendance"].get(s, [0, 0])
                self.data["attendance"][s] = [a + there, n + 1]
                self._save()
                return self.attendance_line(s) + "."
        if m := re.fullmatch(r"(?:what(?:'s| is)|how(?:'s| is)|check|show|tell me)?(?: my)? ?(?:(.+?) )?attendance", t):
            known = self.data["attendance"]
            if not known:
                return "Tell me a subject first, like: maths attendance is 18 out of 24."
            s = self._subject(m.group(1)) if m.group(1) else None
            return ". ".join(self.attendance_line(x) for x in ([s] if s in known else known)) + "."

        # timetable
        if m := re.fullmatch(rf"(?:on |every )?({'|'.join(DAYS)})s? (?:i have|i've got|classes are|timetable is) (.+)", t):
            items = []
            for part in re.split(r",| and then | and | then ", re.sub(r"\b([ap])\.? ?m\b\.?", r"\1m", m.group(2))):
                c = re.fullmatch(r"\s*(.+?)(?: at (\d{1,2})(?:[:. ](\d{2}))? ?(am|pm)?)?\s*", part)
                if c and c.group(1).strip():
                    h = int(c.group(2)) if c.group(2) else None
                    half = c.group(4) or ("" if h is None else "am" if 7 <= h < 12 else "pm")
                    items.append({"what": c.group(1).strip(), "time": "" if h is None else f"{h}{':' + c.group(3) if c.group(3) else ''} {half.upper()}"})
            self.data["timetable"][m.group(1)] = items
            self._save()
            return f"Saved for {m.group(1).title()}: " + ", ".join(f"{c['what']} {('at ' + c['time']) if c['time'] else ''}".strip() for c in items) + "."
        if m := re.fullmatch(rf"(?:what|which|do i have(?: any)?|show)(?: are)?(?: my| the)? ?(?:class(?:es)?|timetable)(?: do i have| have i got)?(?: (?:on |for )?(today|tomorrow|{'|'.join(DAYS)}))?", t):
            w = m.group(1) or "today"
            day = (today + dt.timedelta(days=w == "tomorrow") if w in ("today", "tomorrow")
                   else today + dt.timedelta(days=(DAYS.index(w) - today.weekday()) % 7))
            return self.classes_text(day, w if w in ("today", "tomorrow") else "on " + w.title()) or \
                f"No classes saved for {DAYS[day.weekday()].title()}. Say: on Monday I have maths at 9 and physics at 11."

        # deadlines and exams
        if re.fullmatch(r"(?:what(?:'s| is| are|s)|show|list|any)(?: my| the)? ?(?:due|deadlines?|assignments?|exams?|pending work)(?: (?:this week|next|coming up|do i have))*|what assignments do i have|when(?:'s| is| are) (?:my |the )?(?:next )?(?:exams?|tests?|deadlines?|assignments?)(?: due)?", t):
            return self.due_text() or "Nothing is due. Say: DBMS assignment due Friday."
        if m := re.fullmatch(r"(?:i (?:have )?(?:finished|submitted|completed)|done with|mark|remove)(?: my| the)? (.+?)(?: (?:as )?(?:done|finished|submitted))?", t):
            words = m.group(1)
            hit = [x for x in self.data["due"] if words in x["what"] or x["what"] in words]
            if hit:
                self.data["due"].remove(hit[0])
                self._save()
                return f"Nice work{me.comma()}. {hit[0]['what']} is off your list."
        if re.search(rf"\b(?:{WORK})\b", t) and re.search(r"\b(due|deadline|exam|test|viva|submit|submission|add|i have|is on)\b", t) and not re.match(r"(what|when|how|who|why|where|remind|tell|open|find|search)\b", t):
            got = parse_date(t, today)
            if got:
                d, rest = got
                what = re.sub(r"\b(?:i have|i've got|there is|there's|add|new|deadline for|due date for|submit|my|an?|the|due|is|on|by)\b", " ", rest)
                what = " ".join(what.split()) or "assignment"
                self.data["due"] = [x for x in self.data["due"] if x["what"] != what] + [{"what": what, "date": d.isoformat()}]
                self._save()
                return f"Saved: {what}, {in_days(d, today)}. I'll mention it in your briefing."
        return None
