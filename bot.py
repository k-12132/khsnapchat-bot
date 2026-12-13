import asyncio
import logging
import os
import re
import tempfile
import time
import secrets
from pathlib import Path
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import InvalidToken, NetworkError, TelegramError
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, CallbackQueryHandler, TypeHandler, filters
from activation import issue
from stats_store import StatsStore
from downloader import PublicChoices, DownloadError, validate_url, media_links, download, diagnose_public_page

# Avoid logging Telegram request URLs, which contain the bot token.
logging.basicConfig(level=logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)
ALLOWED = {int(x.strip()) for x in os.getenv('ALLOWED_USER_IDS', '').split(',') if x.strip()}
REQUIRED_CHANNEL = '@kh01ed'
CHANNEL_URL = 'https://t.me/kh01ed'
OWNER_USER_ID = int(os.getenv('OWNER_USER_ID', '7729580704'))
BUSY = set()
SLOTS = asyncio.Semaphore(2)

def permitted(update):
    chat, user = update.effective_chat, update.effective_user
    return bool(chat and user and chat.type == 'private' and (not ALLOWED or user.id in ALLOWED))


def subscription_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('📢 اشترك في القناة', url=CHANNEL_URL)],
        [InlineKeyboardButton('✅ تحقّق من اشتراكي', callback_data='check_subscription')],
    ])


def membership_error_reason(exc):
    message = str(exc).lower()
    for reason in ('chat not found', 'bot is not a member', 'member list is inaccessible', 'not enough rights', 'user not found', 'forbidden'):
        if reason in message:
            return reason
    return type(exc).__name__

async def subscribed(context, user_id):
    for attempt in range(2):
        try:
            member = await context.bot.get_chat_member(REQUIRED_CHANNEL, user_id)
            break
        except NetworkError as exc:
            if attempt == 0:
                await asyncio.sleep(0.5)
                continue
            logging.warning('Subscription check unavailable: %s', membership_error_reason(exc))
            return None
        except TelegramError as exc:
            logging.warning('Subscription check unavailable: %s', membership_error_reason(exc))
            return None
    return member.status in ('creator', 'administrator', 'member') or (
        member.status == 'restricted' and bool(getattr(member, 'is_member', False))
    )

async def require_subscription(update, context):
    result = await subscribed(context, update.effective_user.id)
    if result is True:
        return True
    if result is None:
        await update.effective_message.reply_text('⚠️ تعذر التحقق من الاشتراك مؤقتًا. حاول مجددًا بعد قليل.', reply_markup=subscription_buttons())
        return False
    message = '🎬 حمّل ستوري Snapchat بسهولة !\n\n📢 للبدء، اشترك في القناة التالية ثم اضغط زر تحقق من اشتراكي :'
    await update.effective_message.reply_text(message, reply_markup=subscription_buttons())
    return False

async def check_subscription(update, context):
    if not permitted(update):
        return
    await update.callback_query.answer()
    if await require_subscription(update, context):
        await update.effective_message.reply_text('✅ تم التحقق من اشتراكك! أرسل رابط ستوري سناب عام للتحميل.')
        if getattr(context, 'user_data', {}).get('activate_tiktok'):
            await send_activation_receipt(update, context)

async def send_activation_receipt(update, context):
    secret = os.getenv('BOT_ACTIVATION_SECRET', '').strip()
    username = context.user_data.get('activation_return_bot') or os.getenv('TIKTOK_BOT_USERNAME', '').strip().lstrip('@')
    if len(secret) < 32 or not re.fullmatch(r'[A-Za-z0-9_]{5,32}', username):
        await update.effective_message.reply_text('تفعيل بوت تيك توك غير متاح حاليًا. حاول لاحقًا.')
        return
    token = issue(secret, update.effective_user.id)
    await update.effective_message.reply_text(
        '✅ تم تفعيل بوت سناب شات! اضغط للعودة وإكمال استخدام بوت تيك توك وإنستقرام.',
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton('✅ العودة وتفعيل التحميل', url=f'https://t.me/{username}?start={token}')],
        ]),
    )
    context.user_data.pop('activate_tiktok', None)
    context.user_data.pop('activation_return_bot', None)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not permitted(update):
        return
    payload = context.args[0] if context.args else ''
    if payload == 'activate' or re.fullmatch(r'activate_[A-Za-z0-9_]{5,32}', payload):
        context.user_data['activate_tiktok'] = True
        if payload.startswith('activate_'):
            context.user_data['activation_return_bot'] = payload[len('activate_'):]
    if await require_subscription(update, context):
        if context.user_data.get('activate_tiktok'):
            await send_activation_receipt(update, context)
            return
        await update.message.reply_text(
            '👻 أهلًا بك في سنابك!\n\n'
            '🎬 حمّل صور وفيديوهات ستوري سناب شات بسهولة.\n\n'
            '🔗 انسخ رابط الستوري وأرسله هنا، وخلي الباقي علينا!\n\n'
            '💡 يدعم الستوري العام المتاح للمشاهدة.'
        )


async def track_activity(update, context):
    if not update.effective_user or update.effective_user.is_bot or not update.effective_chat or not permitted(update):
        return
    store = context.bot_data.get('statistics')
    if store:
        try:
            await asyncio.to_thread(store.touch, update.effective_user.id)
        except Exception:
            logging.warning('Statistics activity could not be saved.')

async def stats(update, context):
    if not update.effective_user or update.effective_user.id != OWNER_USER_ID or update.effective_chat.type != 'private':
        return
    store = context.bot_data.get('statistics')
    if not store:
        await update.effective_message.reply_text('الإحصاءات غير متاحة حاليًا.')
        return
    counts = await asyncio.to_thread(store.summary)
    text = (
        '📊 إحصاءات البوت\n\n'
        f"👥 إجمالي المستخدمين: {counts['users']}\n"
        f"🟢 النشطون اليوم: {counts['active_today']}\n"
        f"📥 طلبات التحميل الناجحة: {counts['requests']}\n"
        f"🎬 الملفات المرسلة: {counts['files']}\n\n"
        f"📅 بداية العد: {counts['since']}\n"
        '🕒 بتوقيت السعودية'
    )
    if not context.bot_data.get('statistics_persistent'):
        text += '\n\n⚠️ الحفظ مؤقت؛ يُعاد العداد من الصفر عند إعادة تشغيل الخدمة أو نشر تحديث.'
    await update.effective_message.reply_text(text)

async def myid(update, context):
    if permitted(update):
        await update.message.reply_text(str(update.effective_user.id))

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not permitted(update):
        return
    if not await require_subscription(update, context):
        return
    uid = update.effective_user.id
    if uid in BUSY:
        await update.message.reply_text('طلبك السابق قيد المعالجة، انتظر قليلًا.')
        return
    urls = re.findall(r'https://[^\s<>]+', update.message.text or '')
    if len(urls) != 1:
        await update.message.reply_text('أرسل رابط سناب شات واحدًا في كل رسالة.')
        return
    try:
        url = validate_url(urls[0])
    except (ValueError, DownloadError):
        await update.message.reply_text('أرسل رابط HTTPS صحيحًا من snapchat.com.')
        return
    BUSY.add(uid)
    status = None
    sent = 0
    try:
        status = await update.message.reply_text('⏳ طلبك قيد المعالجة…')
        async with SLOTS:
            links = await asyncio.to_thread(media_links, url)
            sent, failed = 0, 0
            with tempfile.TemporaryDirectory(prefix='snapbot-') as tmp:
                for i, link in enumerate(links, 1):
                    try:
                        path = await asyncio.to_thread(download, link, Path(tmp), i)
                    except Exception:
                        failed += 1
                        continue
                    # Documents preserve original bytes and support images/videos alike.
                    with path.open('rb') as f:
                        await update.message.reply_document(f, filename=path.name, caption=f'👻 {i}/{len(links)}', read_timeout=90, write_timeout=90)
                    path.unlink(missing_ok=True)
                    sent += 1
            await status.edit_text(f'✅ أُرسل {sent} ملف. تعذر تنزيل {failed} ملف.' if sent else 'تعذر تنزيل الوسائط الموجودة في الرابط.')
            if sent:
                await send_follow_invitation(update.message)
    except PublicChoices as exc:
        nonce = secrets.token_hex(5)
        context.user_data['snap_choices'] = (nonce, time.monotonic() + 180, exc.choices)
        if status:
            await status.edit_text(
                'لم يحدد سناب المقطع الأصلي. هذه مقاطع عامة متاحة من الحساب (قد لا تشمل المقطع المطلوب). اختر رقمًا للتنزيل. يمكنك معاينة الحساب في سناب أولًا.',
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(f'مقطع {i+1}', callback_data=f'snap_pick:{nonce}:{i}')]
                    for i in range(len(exc.choices))
                ]))
    except DownloadError as exc:
        if status:
            await status.edit_text(str(exc))
    except Exception:
        if status:
            try:
                await status.edit_text('تعذر إكمال الطلب. حاول لاحقًا أو جرّب رابطًا عامًا آخر.')
            except Exception:
                pass
    finally:
        if sent:
            store = context.bot_data.get('statistics')
            if store:
                try:
                    request_id = str(update.effective_chat.id) + ':' + str(update.message.message_id)
                    await asyncio.to_thread(store.downloaded, request_id, sent)
                except Exception:
                    logging.warning('Successful download counter could not be saved.')
        BUSY.discard(uid)


async def pick_public_video(update, context):
    if not permitted(update):
        return
    query = update.callback_query
    await query.answer()
    if not await require_subscription(update, context):
        return
    uid = update.effective_user.id
    if uid in BUSY:
        await update.effective_message.reply_text('طلبك السابق قيد المعالجة.')
        return
    _, nonce, index = query.data.split(':')
    entry = context.user_data.get('snap_choices')
    if not entry or entry[0] != nonce or entry[1] < time.monotonic() or int(index) >= len(entry[2]):
        await update.effective_message.reply_text('انتهت صلاحية القائمة. أرسل الرابط مجددًا.')
        return
    BUSY.add(uid)
    try:
        async with SLOTS:
            with tempfile.TemporaryDirectory(prefix='snap-pick-') as tmp:
                path = await asyncio.to_thread(download, entry[2][int(index)], Path(tmp), 1)
                with path.open('rb') as f:
                    await update.effective_message.reply_document(f, filename=path.name, read_timeout=90, write_timeout=90)
            await send_follow_invitation(update.effective_message)
            store = context.bot_data.get('statistics')
            if store:
                try:
                    await asyncio.to_thread(store.downloaded, 'pick:' + query.id, 1)
                except Exception:
                    logging.warning('Successful choice counter could not be saved.')
    except Exception:
        await update.effective_message.reply_text('تعذر تنزيل المقطع المختار. أعد إرسال الرابط لتحديث القائمة.')
    finally:
        BUSY.discard(uid)


async def send_follow_invitation(message):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton('👻 تابعني على سناب', url='https://snapchat.com/t/It3elZ4c')],
        [InlineKeyboardButton('🎵 تابعني على تيك توك', url='https://www.tiktok.com/@kh01ed')],
    ])
    try:
        await message.reply_text(
            '💛 أعجبك البوت؟ يسعدني دعمك بمتابعة حساباتي!\n\n'
            'أشاركك على سناب وتيك توك أدوات تقنية مفيدة وشروحات سهلة تستفيد منها في يومك ✨\n\n'
            'تابعني من الأزرار بالأسفل 👇',
            reply_markup=keyboard,
        )
    except TelegramError:
        logging.warning('Follow invitation could not be sent.')

async def error(update, context):
    logging.warning('Telegram update failed (%s)', type(context.error).__name__)

def public_media_smoke(url):
    """Optional deployment diagnostic; never send media or log the URL."""
    try:
        diagnose_public_page(validate_url(url))
        links = media_links(validate_url(url))
        with tempfile.TemporaryDirectory(prefix='snap-smoke-') as tmp:
            path = download(links[0], Path(tmp), 1)
            logging.warning('Snapchat smoke success media_count=%d downloaded_bytes=%d', len(links), path.stat().st_size)
    except Exception as exc:
        logging.warning('Snapchat smoke failed error_type=%s', type(exc).__name__)

async def ready(app):
    logging.warning("TikTok activation receipts configured=%s", len(os.getenv("BOT_ACTIVATION_SECRET", "").strip()) >= 32)
    logging.warning("Bot authenticated successfully: @%s", app.bot.username)
    smoke_url = os.getenv('SNAP_SMOKE_URL', '').strip()
    if smoke_url:
        async def smoke_checks():
            for index, url in enumerate(smoke_url.splitlines()[:2], 1):
                logging.warning('Snapchat smoke case=%d', index)
                await asyncio.to_thread(public_media_smoke, url.strip())
        app.bot_data['smoke_task'] = asyncio.create_task(smoke_checks())
    try:
        member = await app.bot.get_chat_member(REQUIRED_CHANNEL, app.bot.id)
        logging.warning('Subscription gate channel=%s bot_admin=%s', REQUIRED_CHANNEL, member.status in ('administrator', 'creator'))
    except TelegramError as exc:
        logging.warning('Subscription gate access unavailable: %s', membership_error_reason(exc))

def main():
    token = os.environ.get('BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('Set BOT_TOKEN in the server environment.')
    app = Application.builder().token(token).concurrent_updates(8).post_init(ready).build()
    stats_dir = Path(os.getenv('STATS_DIR', '/tmp/khsnapchat-stats'))
    app.bot_data['statistics'] = StatsStore(stats_dir / 'stats.sqlite3')
    app.bot_data['statistics_persistent'] = os.path.ismount(stats_dir)
    app.add_handler(TypeHandler(Update, track_activity), group=-1)
    app.add_handler(CommandHandler('stats', stats))
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('myid', myid))
    app.add_handler(CallbackQueryHandler(check_subscription, pattern='^check_subscription$'))
    app.add_handler(CallbackQueryHandler(pick_public_video, pattern=r'^snap_pick:[0-9a-f]{10}:[0-9](filters.TEXT & ~filters.COMMAND, handle))
    app.add_error_handler(error)
    try:
        app.run_polling(allowed_updates=['message', 'callback_query'])
    except InvalidToken:
        raise SystemExit('BOT_TOKEN was rejected. Check the token in Render environment settings.') from None

if __name__ == '__main__':
    main()

))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    app.add_error_handler(error)
    try:
        app.run_polling(allowed_updates=['message', 'callback_query'])
    except InvalidToken:
        raise SystemExit('BOT_TOKEN was rejected. Check the token in Render environment settings.') from None

if __name__ == '__main__':
    main()

