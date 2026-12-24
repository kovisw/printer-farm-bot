from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InputMediaPhoto


async def show(message, text, markup, photo=None):
    """Показать экран на месте старого. Фото нельзя заменить обычным текстом, тогда шлём новое сообщение."""
    try:
        if photo:
            media = InputMediaPhoto(media=BufferedInputFile(photo, "camera.jpg"), caption=text)
            result = await message.edit_media(media, reply_markup=markup)
        elif message.photo:
            result = await message.answer(text, reply_markup=markup)
            await message.delete()
        else:
            result = await message.edit_text(text, reply_markup=markup)
        return result if hasattr(result, "message_id") else message
    except TelegramBadRequest as error:
        if "not modified" in str(error):
            return message
        # сообщение старше 48 часов или уже удалено
        if photo:
            return await message.answer_photo(BufferedInputFile(photo, "camera.jpg"), caption=text, reply_markup=markup)
        return await message.answer(text, reply_markup=markup)
