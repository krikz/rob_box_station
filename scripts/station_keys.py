"""Ключи облаков: что какой даёт, где его взять, почём — и подходит ли вписанный.

До 31.12 на странице стояли имена переменных, ``MINIMAX_GROUP_ID`` да ``JEV_API_KEY``, и что туда вписывать, знал только
тот, кто писал код. А ошибка в ключе кончалась молчанием: колонка перезапускалась и больше не слышала. Теперь вписанное
она сперва показывает самому облаку — и то, чего оно не узнало, не сохраняет."""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import List, Mapping, NamedTuple

import station_deepseek

#: Столько секунд ждём облако: человек смотрит на страницу.
ASK_S = 12.0


class Cloud(NamedTuple):
    """Облако: что даёт и почём, где берут ключ и что вписать — переменная и подпись поля."""

    name: str
    gives: str
    where: str
    fields: tuple


#: Цены — на 31.12.2026.
CLOUDS = (
    Cloud("MiniMax", "слух, ум, голос и поиск. Хватит его одного. По подписке M Plan — от 22 $ в месяц, без неё — по "
                     "расходу.",
          "https://platform.minimax.io/user-center/basic-information/interface-key",
          (("MINIMAX_API_KEY", "Ключ"),)),
    Cloud("DeepSeek", "запасной ум и поиск, со своего счёта: ответит, если MiniMax молчит. Вопрос — доли цента.",
          "https://platform.deepseek.com/api_keys", (("DEEPSEEK_API_KEY", "Ключ"),)),
    Cloud("Яндекс Облако", "второй слух — короткое и тихое он разбирает лучше и быстрее — и запасной голос. 16 копеек за "
                           "фразу: в шумном доме рублей сорок в день.",
          "https://yandex.cloud/ru/docs/speechkit/api-ref/authentication",
          (("YANDEX_API_KEY", "API-ключ сервисного аккаунта"), ("YANDEX_FOLDER_ID", "Идентификатор каталога"))),
    Cloud("GitHub", "жалобы разработчикам без рук: «пожалуйся, что…». Не нужен: без него готовое письмо ляжет на страницу, "
                    "и отправишь его сам.",
          "https://github.com/settings/personal-access-tokens/new",
          (("GH_ISSUE_TOKEN", "Токен: Issues, Read and write, только krikz/rob_box_station"),)),
)
NAMES = tuple(name for cloud in CLOUDS for name, _title in cloud.fields)


def _ask(url: str, headers: Mapping[str, str], body: bytes = b"") -> int:
    """Код ответа; не ответили — 0."""
    import certifi  # noqa: PLC0415

    request = urllib.request.Request(url, data=body or None, headers={"User-Agent": "rbx-station", **headers})
    try:
        with urllib.request.urlopen(request, timeout=ASK_S,
                                    context=ssl.create_default_context(cafile=certifi.where())) as answer:
            return answer.status
    except urllib.error.HTTPError as refusal:
        return refusal.code
    except OSError:
        return 0


def _question(name: str, value: str, keys: Mapping[str, str]) -> tuple:
    """Самый дешёвый запрос, на который облако ответит, узнаёт ли ключ: адрес, заголовки и тело."""
    bearer = {"Authorization": f"Bearer {value}"}
    if name == "MINIMAX_API_KEY":
        place = station_deepseek.PLACES[0]
        return f"{place.url}/chat/completions", {**bearer, "Content-Type": "application/json"}, json.dumps(
            {"model": place.model, "max_tokens": 1, "messages": [{"role": "user", "content": "1"}]}).encode()
    if name == "DEEPSEEK_API_KEY":
        return "https://api.deepseek.com/user/balance", bearer
    if name == "YANDEX_API_KEY":
        words = {"text": "а", "lang": "ru-RU", "format": "oggopus", "folderId": keys.get("YANDEX_FOLDER_ID", "")}
        return ("https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize", {"Authorization": f"Api-Key {value}"},
                urllib.parse.urlencode({key: word for key, word in words.items() if word}).encode())
    return "https://api.github.com/repos/krikz/rob_box_station", bearer


def refused(new: Mapping[str, str], known: Mapping[str, str]) -> List[str]:
    """Каких из вписанных ключей не узнают — словами для человека. Облако молчит или занято — не повод не сохранить."""
    keys = {**known, **new}
    tried = [(cloud, name) for cloud in CLOUDS for name, _title in cloud.fields if name in new and name != "YANDEX_FOLDER_ID"]
    if "YANDEX_FOLDER_ID" in new and "YANDEX_API_KEY" not in new and keys.get("YANDEX_API_KEY"):
        tried.append((CLOUDS[2], "YANDEX_API_KEY"))  # поменяли только каталог
    with ThreadPoolExecutor(max(1, len(tried))) as crew:
        codes = list(crew.map(lambda row: _ask(*_question(row[1], keys[row[1]], keys)), tried))
    said = []
    for (cloud, name), code in zip(tried, codes):
        if code == 401:
            said.append(f"{cloud.name} этот ключ не узнаёт: проверь, весь ли он скопирован и с того ли сайта")
        elif code == 403 and name == "YANDEX_API_KEY":  # у прочих так отвечает и запрет страны
            said.append(f"{cloud.name} ключ узнаёт, но говорить не даёт: проверь идентификатор каталога и роли "
                        "ai.speechkit-stt.user и ai.speechkit-tts.user у сервисного аккаунта")
    return said
