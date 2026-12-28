"""Default tutorials (editable by admins). Client links point to the projects' official GitHub release pages.
All texts are drafts that should be reviewed by a native speaker / the shop owner before launch."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Tutorial

PLATFORMS = {"android": "🤖 Android", "ios": "🍏 iOS", "windows": "🪟 Windows", "macos": "🍎 macOS"}
CLIENTS = {
    "android": ("Hiddify / v2rayNG", "https://github.com/hiddify/hiddify-app/releases"),
    "ios": ("Streisand / Hiddify", "https://github.com/hiddify/hiddify-app/releases"),
    "windows": ("Hiddify / v2rayN", "https://github.com/hiddify/hiddify-app/releases"),
    "macos": ("Hiddify", "https://github.com/hiddify/hiddify-app/releases"),
}
STEPS = {
    "fa": "۱. برنامه‌ی «{client}» را نصب کنید (لینک رسمی دانلود در پایین).\n۲. در بخش «📦 سرویس‌های شما» لینک اشتراک را کپی کنید.\n"
          "۳. در برنامه گزینه‌ی افزودن اشتراک از کلیپ‌بورد (Import / Add subscription) را بزنید.\n۴. پس از به‌روزرسانی اشتراک، یک سرور را انتخاب و وصل شوید.\n"
          "۵. اگر وصل نشد: ساعت گوشی را روی «خودکار» بگذارید، اشتراک را Update کنید یا از «🛟 پشتیبانی» کمک بگیرید.",
    "en": "1. Install «{client}» (official download link below).\n2. Open «📦 My services» and copy your subscription link.\n"
          "3. In the app choose Add subscription / Import from clipboard.\n4. Update the subscription, pick a server and connect.\n"
          "5. If it fails: set the device clock to automatic, update the subscription, or open «🛟 Support».",
    "ru": "1. Установите «{client}» (официальная ссылка для загрузки ниже).\n2. Откройте «📦 Мои сервисы» и скопируйте ссылку подписки.\n"
          "3. В приложении выберите «Добавить подписку» / «Импорт из буфера обмена».\n4. Обновите подписку, выберите сервер и подключитесь.\n"
          "5. Если не работает: включите автоматическое время, обновите подписку или обратитесь в «🛟 Поддержку».",
}


async def seed_tutorials(s: AsyncSession) -> int:
    """Insert missing defaults only; admin edits are never overwritten."""
    existing = {(t.platform, t.lang) for t in (await s.execute(select(Tutorial))).scalars()}
    n = 0
    for i, (plat, label) in enumerate(PLATFORMS.items()):
        client, url = CLIENTS[plat]
        for lang, steps in STEPS.items():
            if (plat, lang) in existing:
                continue
            s.add(Tutorial(platform=plat, lang=lang, title=label, body=steps.format(client=client), source_url=url, sort_order=i))
            n += 1
    return n
