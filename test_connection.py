import asyncio
import aiohttp

async def test():
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get('https://api.telegram.org') as resp:
                print('Статус:', resp.status)
                text = await resp.text()
                print('Ответ:', text[:200])
    except Exception as e:
        print('Ошибка:', e)

asyncio.run(test())