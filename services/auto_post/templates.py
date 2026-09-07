"""Deterministic, reviewable outreach drafts and public-signal scoring."""
from __future__ import annotations

import math
from dataclasses import dataclass

SEQUENCE_DAYS = (0, 3, 7, 14, 30)


@dataclass(frozen=True)
class Draft:
    subject: str
    body: str
    requires_manual_review: bool


_COPY = {
    "en": (
        ("A question for {company}", "Hi {name}, I’m {sender}. We help with {offer}. Is this relevant to your team?"),
        ("Following up", "Hi {name}, {sender} here. Following up on {offer}. Happy to share details if useful."),
        ("Would a short overview help?", "Hi {name}, I can send a short overview of {offer}. Would that be useful? — {sender}"),
        ("Closing the loop", "Hi {name}, I’ll close this conversation for now. If {offer} becomes relevant, you can reply here. — {sender}"),
        ("Checking in", "Hi {name}, checking whether {offer} is now a priority. No pressure to respond. — {sender}"),
    ),
    "th": (
        ("ขอสอบถามทีม {company}", "สวัสดี {name} ฉัน {sender} ดูแลเรื่อง {offer} เรื่องนี้เกี่ยวข้องกับทีมของคุณไหมคะ"),
        ("ติดตามข้อความก่อนหน้า", "สวัสดี {name} ฉัน {sender} ขอสอบถามต่อเรื่อง {offer} หากสนใจยินดีส่งรายละเอียดค่ะ"),
        ("สนใจข้อมูลสรุปไหมคะ", "สวัสดี {name} สนใจข้อมูลสรุปเรื่อง {offer} ไหมคะ — {sender}"),
        ("ขอปิดการติดตามครั้งนี้", "สวัสดี {name} ขอปิดการติดตามครั้งนี้ก่อน หากสนใจ {offer} ในอนาคตตอบกลับได้ค่ะ — {sender}"),
        ("สอบถามความสนใจอีกครั้ง", "สวัสดี {name} ช่วงนี้ทีมสนใจเรื่อง {offer} หรือไม่คะ หากยังไม่สะดวกไม่เป็นไรค่ะ — {sender}"),
    ),
    "id": (
        ("Pertanyaan untuk {company}", "Halo {name}, saya {sender}. Kami membantu dengan {offer}. Apakah ini relevan bagi tim Anda?"),
        ("Menindaklanjuti pesan", "Halo {name}, saya {sender}, menindaklanjuti tentang {offer}. Saya bisa mengirim detail jika bermanfaat."),
        ("Perlu ringkasan singkat?", "Halo {name}, apakah ringkasan tentang {offer} akan membantu? — {sender}"),
        ("Menutup percakapan", "Halo {name}, saya akan menutup percakapan ini dulu. Jika {offer} menjadi relevan, silakan balas. — {sender}"),
        ("Menyapa kembali", "Halo {name}, apakah {offer} sekarang menjadi prioritas? Tidak perlu membalas jika belum relevan. — {sender}"),
    ),
}
_OPT_OUT_COPY = {
    "en": "Reply STOP to opt out.",
    "th": "ตอบ หยุด เพื่อยกเลิกการติดต่อ",
    "id": "Balas BERHENTI untuk berhenti menerima pesan.",
}


def render_template(*, language: str, step: int, sender: str, offer: str,
                    name: str = "", company: str = "your team") -> Draft:
    if language not in _COPY or step not in range(len(SEQUENCE_DAYS)):
        raise ValueError("unsupported language or sequence step")
    if not sender.strip() or not offer.strip():
        raise ValueError("sender and offer required")
    subject, body = _COPY[language][step]
    fields = {"name": name, "company": company, "sender": sender, "offer": offer}
    return Draft(subject.format(**fields), body.format(**fields) + "\n\n" + _OPT_OUT_COPY[language],
                 requires_manual_review=step == 3)


def score_profile(*, channels: list[str], country: str = "", pain_signal: bool = False,
                  estimated_ad_spend_usd: float = 0, is_agency: bool = False,
                  is_influencer: bool = False) -> int:
    """Score supplied public evidence; callers retain provenance for estimates."""
    if not math.isfinite(estimated_ad_spend_usd) or estimated_ad_spend_usd < 0:
        raise ValueError("estimated spend must be finite and nonnegative")
    count = len(set(channels))
    score = (30 if count >= 4 else 15 if count >= 2 else 0)
    score += min(30, estimated_ad_spend_usd * 0.03)
    score += 20 if pain_signal else 0
    score += 10 if country.upper() in {"TH", "ID", "VN", "MY", "PH", "SG"} else 0
    score -= 50 if is_agency or is_influencer else 0
    return max(0, min(100, int(score)))
