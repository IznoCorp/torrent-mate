"""A subtitle is moved on a certainty alone: what is only likely stays where it is, and is said."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._subtitle_episodes import after_episode, episodes_of_name
from personalscraper.scraper._subtitle_text import languages_said
from personalscraper.scraper.episode_manager import rename_episodes
from tests.scraper.test_loose_subtitles import _PACK, _film, _said, _show, _srt, _subtitles, _write

_LEFT = StepReasonCode.SCRAPE_SUBTITLE_LEFT
_ONE_SEASON = {f"{_PACK.format(n=n)}.mkv": (1, n, f"Part {n}") for n in (1, 4)}


@pytest.mark.parametrize(
    "found",
    [
        "Saison 2/Subs/E04.fr.srt",
        "Season 02/E04.fr.srt",
        "Ashen.Harbour.S02.1080p.WEB/Subs/E04.fr.srt",
        "Specials/E04.fr.srt",
        "Season Two/Subs/E04.fr.srt",
        "Saison 2/Subs/Ashen.Harbour.S01E04.fr.srt",
        "Saison 1/Saison 2/E04.fr.srt",
        "Subs/Season 2 - E04.fr.srt",
        "Subs/Ashen.Harbour.S01E01/Ashen.Harbour.S01E04.fr.srt",
    ],
)
def test_the_season_of_its_folder_decides(tmp_path: Path, found: str) -> None:
    """« Saison 2/Subs/E04.fr.srt » is no subtitle of S01E04, though season 1 alone is placed."""
    result = _show(tmp_path, _ONE_SEASON, {found: b"lines"})
    assert _subtitles(tmp_path) == {found: b"lines"}
    assert _said(result) == {_LEFT: [found]}


def test_the_only_episode_takes_nothing_of_another_season(tmp_path: Path) -> None:
    """« Saison 2/Subs/2_English.srt » names no episode, and its folder says that it is not season 1's."""
    found = "Saison 2/Subs/2_English.srt"
    result = _show(tmp_path, {f"{_PACK.format(n=1)}.mkv": (1, 1, "Part 1")}, {found: b"lines"})
    assert _subtitles(tmp_path) == {found: b"lines"}
    assert _said(result) == {_LEFT: [found]}


@pytest.mark.parametrize(
    "found",
    [
        "Saison 1/Subs/E04.fr.srt",
        "Ashen.Harbour.S01.1080p.WEB/Subs/E04.fr.srt",
        "Ashen.Harbour.S01-S03.1080p.WEB/Subs/Ashen.Harbour.S01E04.fr.srt",
        "Subs/Season 1 Episode 4.fr.srt",
    ],
)
def test_a_folder_of_the_same_season_places_it(tmp_path: Path, found: str) -> None:
    """The season its folder or its own name says is the one placed."""
    result = _show(tmp_path, _ONE_SEASON, {found: b"lines"})
    assert _subtitles(tmp_path) == {"Saison 01/S01E04 - Part 4.fr.srt": b"lines"}
    assert result.reasons == []


def test_a_video_not_placed_with_another_season_makes_a_bare_number_unsure(tmp_path: Path) -> None:
    """« E04 » may be the season 2's, of which one video waits."""
    _write(tmp_path, {"Ashen.Harbour.S02E09.1080p-SBH.mkv": b"video"})
    result = _show(tmp_path, _ONE_SEASON, {"Subs/E04.fr.srt": b"lines"})
    assert _said(result) == {_LEFT: ["Subs/E04.fr.srt"]}


def test_a_video_not_placed_keeps_no_other_episode_from_its_subtitles(tmp_path: Path) -> None:
    """In one pack's folder, the placed episodes get theirs; the ones that wait are said."""
    pack = "Ashen.Harbour.S01.1080p.WEB.x264-SBH"
    one, four, nine = (_PACK.format(n=n) for n in (1, 4, 9))
    waiting = {f"{pack}/Subs/{nine}/2_English.srt": b"nine", f"{pack}/Subs/2_English.srt": b"whose"}
    _write(tmp_path, {f"{pack}/{nine}.mkv": b"video", f"{pack}/{nine}.fr.srt": b"its own"})
    result = _show(
        tmp_path,
        {f"{pack}/{one}.mkv": (1, 1, "Part 1"), f"{pack}/{four}.mkv": (1, 4, "Part 4")},
        {f"{pack}/Subs/{one}/2_English.srt": b"one", f"{pack}/Subs/{four}.fr.srt": b"four", **waiting},
    )
    assert _subtitles(tmp_path) == {
        "Saison 01/S01E01 - Part 1.en.srt": b"one",
        "Saison 01/S01E04 - Part 4.fr.srt": b"four",
        f"{pack}/{nine}.fr.srt": b"its own",
        **waiting,
    }
    assert _said(result) == {_LEFT: sorted(waiting)}


@pytest.mark.parametrize(
    "name",
    ["S01E01 & E02", "S01E01 & 02", "S01E01+E02", "S01E01 et E02", "1x01 & 1x02", "E01 & E02", "E01.E02", "E01-02"],
)
@pytest.mark.parametrize("folder", ["Subs/", ""])
def test_a_subtitle_of_two_episodes_is_not_the_first_ones(tmp_path: Path, folder: str, name: str) -> None:
    """« Show.S01E01 & E02.fr.srt » holds two episodes' lines: attached to the first, half of them would be wrong."""
    first = name.split(" ")[0].split("+")[0].removesuffix("-02").removesuffix(".E02")
    found = f"{folder}Ashen.Harbour.{name}.fr.srt"
    result = _show(tmp_path, {f"Ashen.Harbour.{first}.mkv": (1, 1, "Part 1")}, {found: b"lines"})
    assert _subtitles(tmp_path) == {found: b"lines"}
    assert _said(result) == {_LEFT: [found]}


def test_a_subtitle_of_two_episodes_beside_the_first_is_not_its_own(tmp_path: Path) -> None:
    """Placed already, under a name that begins by the video's: Plex would show it on the first alone."""
    found = "Saison 01/S01E01 & E02.fr.srt"
    _write(tmp_path, {"Saison 01/S01E01.mkv": b"video"})
    result = _show(tmp_path, {}, {found: b"lines"})
    assert _subtitles(tmp_path) == {found: b"lines"}
    assert _said(result) == {_LEFT: [found]}


def test_a_double_episode_keeps_its_subtitle(tmp_path: Path) -> None:
    """The video that holds both is the one it goes with."""
    video = "Saison 01/S01E01-E02 - Part 1.mkv"
    _write(tmp_path, {video: b"video"})
    _show(tmp_path, {}, {"Subs/Ashen.Harbour.S01E01-E02.fr.srt": b"lines"})
    assert _subtitles(tmp_path) == {"Saison 01/S01E01-E02 - Part 1.fr.srt": b"lines"}


@pytest.mark.parametrize("extension", ["sup", "smi"])
def test_a_video_renamed_takes_every_kind_of_subtitle_with_it(tmp_path: Path, extension: str) -> None:
    """The images of a disc, or a ``smi``, beside an episode are renamed with it, as a ``srt`` is."""
    video = f"{_PACK.format(n=1)}.mkv"
    _write(tmp_path, {video: b"video", f"{_PACK.format(n=1)}.fr.{extension}": b"lines"})
    rename_episodes({tmp_path / video: {"season": 1, "episode": 1, "api_title": "Part 1"}}, tmp_path, NamingPatterns())
    assert _subtitles(tmp_path) == {f"Saison 01/S01E01 - Part 1.fr.{extension}": b"lines"}


def _seconds(act: object, *given: object) -> float:
    """How long a call takes.

    Args:
        act: What is called.
        given: Its arguments.

    Returns:
        The processor's seconds.
    """
    started = time.process_time()
    act(*given)  # type: ignore[operator]
    return time.process_time() - started


@pytest.mark.parametrize(
    "name",
    ["Show.S01E" + "1" * 200 + "x", "Show.S01E01" + "-1" * 100 + "x", "s1e1" * 50 + "x", "1x" * 100, "e1" * 100 + "x"],
)
def test_a_name_of_many_digits_is_read_at_once(name: str) -> None:
    """Twenty digits took a second, and each one more twice as long."""
    assert _seconds(after_episode, name) < 0.05
    assert _seconds(episodes_of_name, name) < 0.05


@pytest.mark.parametrize("opened", ["<", "{", "< a", "{\\an8", "Dialogue: ,,\n", "<{"])
def test_a_text_of_unclosed_marks_is_read_at_once(tmp_path: Path, opened: str) -> None:
    """A file of « < » took a minute: the bound tells that from a loaded machine's second."""
    (tmp_path / "one.srt").write_bytes(opened.encode() * (2_000_000 // len(opened)))
    assert _seconds(languages_said, [tmp_path / "one.srt"]) < 10


def test_an_index_too_long_to_be_read_whole_names_no_language(tmp_path: Path) -> None:
    """Its last languages would be missing, and the one read taken for the only one."""
    french, line, english = (
        b"id: fr, index: 0\n",
        b"timestamp: 00:00:01:000, filepos: 000000000\n",
        b"id: en, index: 1\n",
    )
    (tmp_path / "one.idx").write_bytes(french + line * 200_000 + english)
    assert languages_said([tmp_path / "one.idx"]) == ()
    (tmp_path / "one.idx").write_bytes(french + line * 20_000 + english)
    assert languages_said([tmp_path / "one.idx"]) == ("fr", "en")


@pytest.mark.parametrize(
    ("found", "named"),
    [
        ("15_Czech.srt", "cs"),
        ("16_Slovak.srt", "sk"),
        ("Hungarian.srt", "hu"),
        ("Croatian.srt", "hr"),
        ("Serbian.srt", "sr"),
        ("Catalan.srt", "ca"),
        ("Romanian.srt", "ro"),
        ("Brazilian Portuguese.srt", "pt"),
    ],
)
def test_the_language_its_name_says_wins_over_its_text(tmp_path: Path, found: str, named: str) -> None:
    """« 15_Czech.srt » is Czech, whatever language its text is nearer to."""
    polish = _TEXTS["pl"]
    _film(tmp_path, {f"Subs/{found}": _srt(polish)})
    assert list(_subtitles(tmp_path)) == [f"Copper Meridian.{named}.srt"]


@pytest.mark.parametrize("found", ["9_pt-br.srt", "pt-BR.srt", "9_pt_br.srt", "pt.br.srt", "PT-BR.srt"])
def test_a_region_is_no_second_language(tmp_path: Path, found: str) -> None:
    """« Film.pt.br.srt » is Breton to Plex: the region stays with its language."""
    _film(tmp_path, {f"Subs/{found}": b"\x00images"})
    assert list(_subtitles(tmp_path)) == ["Copper Meridian.pt-BR.srt"]


def test_two_languages_beside_each_other_are_no_region(tmp_path: Path) -> None:
    """« en-fr » is two languages."""
    _film(tmp_path, {"Subs/en-fr.srt": b"\x00images"})
    assert list(_subtitles(tmp_path)) == ["Copper Meridian.en.fr.srt"]


#: The same few invented lines in each language, those the application answers and their neighbours, which it must not
#: take for one of them.
_TEXTS = {
    # french-ok: the text of invented subtitles, whose language is what is read
    "en": "I don't know what you want, but he is in the house with us. Why did you not tell me that? "
    "We have to go now, because they are here. What are you doing with that thing? It was not me.",
    "fr": "Je ne sais pas ce que tu veux, mais il est dans la maison avec nous. Pourquoi tu ne me l'as pas dit ? "
    "Nous devons partir, parce qu'ils sont là. Qu'est-ce que tu fais avec cette chose ? Ce n'est pas moi.",
    "es": "No sé lo que quieres, pero él está en la casa con nosotros. ¿Por qué no me lo dijiste? "
    "Tenemos que irnos ahora, porque ya están aquí. ¿Qué haces con esa cosa? Yo no he sido, y tú lo sabes muy bien.",
    "pt": "Não sei o que você quer, mas ele está na casa com a gente. Por que você não me disse isso? "
    "Temos que ir embora agora, porque eles já estão aqui. O que você está fazendo com essa coisa? Não fui eu.",
    "it": "Non so che cosa vuoi, ma lui è nella casa con noi. Perché non me lo hai detto? "
    "Dobbiamo andare via adesso, perché sono già qui. Che cosa fai con quella cosa? Non sono stato io, e tu lo sai.",
    "ca": "No sé què vols, però ell és a la casa amb nosaltres. Per què no m'ho vas dir? "
    "Hem de marxar ara, perquè ja són aquí. Què fas amb aquesta cosa? No he estat jo, i tu ho saps molt bé.",
    "gl": "Non sei o que queres, pero el está na casa connosco. Por que non mo dixeches? "
    "Temos que marchar agora, porque eles xa están aquí. Que fas con esa cousa? Non fun eu, e ti sábelo moi ben.",
    "de": "Ich weiß nicht, was du willst, aber er ist mit uns in dem Haus. Warum hast du mir das nicht gesagt? "
    "Wir müssen jetzt gehen, weil sie schon hier sind. Was machst du mit dem Ding? Das war ich nicht.",
    "nl": "Ik weet niet wat je wilt, maar hij is met ons in het huis. Waarom heb je me dat niet gezegd? "
    "We moeten nu gaan, want ze zijn er al. Wat doe je met dat ding? Dat was ik niet, en dat weet je best.",
    "da": "Jeg ved ikke, hvad du vil have, men han er i huset sammen med os. Hvorfor har du ikke sagt det til mig? "
    "Vi bliver nødt til at gå nu, for de er her allerede. Hvad laver du med den ting? Det var ikke mig, og det ved du.",
    "no": "Jeg vet ikke hva du vil ha, men han er i huset sammen med oss. Hvorfor har du ikke sagt det til meg? "
    "Vi blir nødt til å gå nå, for de er her allerede. Hva gjør du med den tingen? Det var ikke meg, og det vet du.",
    "sv": "Jag vet inte vad du vill ha, men han är i huset med oss. Varför har du inte sagt det till mig? "
    "Vi måste gå nu, för de är redan här. Vad gör du med den där saken? Det var inte jag, och det vet du.",
    "is": "Ég veit ekki hvað þú vilt, en hann er í húsinu með okkur. Af hverju sagðirðu mér það ekki? "
    "Við verðum að fara núna, því þeir eru komnir. Hvað ertu að gera með þetta? Það var ekki ég, og þú veist það.",
    "fi": "En tiedä mitä sinä haluat, mutta hän on talossa meidän kanssa. Miksi et kertonut sitä minulle? "
    "Meidän on mentävä nyt, koska he ovat jo täällä. Mitä sinä teet sillä? Se en ollut minä, ja sinä tiedät sen.",
    "et": "Ma ei tea, mida sa tahad, aga ta on meiega majas. Miks sa mulle seda ei öelnud? "
    "Me peame nüüd minema, sest nad on juba siin. Mida sa sellega teed? See ei olnud mina, ja sa tead seda.",
    "pl": "Nie wiem, czego chcesz, ale on jest w domu z nami. Dlaczego mi tego nie powiedziałeś? "
    "Musimy już iść, bo oni tu są. Co ty robisz z tą rzeczą? To nie byłem ja i ty o tym wiesz.",
    "cs": "Nevím, co chceš, ale on je v domě s námi. Proč jsi mi to neřekl? "
    "Musíme už jít, protože jsou tady. Co děláš s tou věcí? To jsem nebyl já a ty to víš. "
    "Tak se na to podívej, když jsi tu.",
    "sk": "Neviem, čo chceš, ale on je v dome s nami. Prečo si mi to nepovedal? "
    "Musíme už ísť, pretože sú tu. Čo robíš s tou vecou? To som nebol ja a ty to vieš. Tak sa na to pozri, keď si tu.",
    "sl": "Ne vem, kaj hočeš, ampak on je v hiši z nami. Zakaj mi tega nisi povedal? "
    "Zdaj moramo iti, ker so že tukaj. Kaj delaš s to stvarjo? To nisem bil jaz in ti to veš.",
    "hr": "Ne znam što želiš, ali on je u kući s nama. Zašto mi to nisi rekao? "
    "Moramo sada ići, jer su već ovdje. Što radiš s tom stvari? To nisam bio ja i ti to znaš.",
    "sr": "Ne znam šta želiš, ali on je u kući sa nama. Zašto mi to nisi rekao? "
    "Moramo sada da idemo, jer su već ovde. Šta radiš sa tom stvari? To nisam bio ja i ti to znaš.",
    "hu": "Nem tudom, mit akarsz, de ő a házban van velünk. Miért nem mondtad ezt meg nekem? "
    "Most már mennünk kell, mert itt vannak. Mit csinálsz azzal a dologgal? Nem én voltam, és ezt te is tudod.",
    "ro": "Nu știu ce vrei, dar el este în casă cu noi. De ce nu mi-ai spus asta? "
    "Trebuie să plecăm acum, pentru că sunt deja aici. Ce faci cu lucrul ăla? Nu am fost eu, și tu știi asta.",
    "tr": "Ne istediğini bilmiyorum ama o bizimle evde. Bunu bana neden söylemedin? "
    "Şimdi gitmemiz gerek, çünkü onlar burada. O şeyle ne yapıyorsun? "
    "Ben değildim ve bunu sen de biliyorsun, bu çok kötü bir şey.",
    "id": "Aku tidak tahu apa yang kamu mau, tapi dia ada di rumah ini dengan kita. "
    "Kenapa kamu tidak bilang itu padaku? "
    "Kita harus pergi sekarang, karena mereka sudah di sini. Apa yang kamu lakukan dengan itu? Itu bukan aku.",
}
#: Those it answers.
_ANSWERED = {"en", "fr", "es", "pt", "it", "de", "nl", "da", "no", "sv", "fi", "pl", "cs", "sk", "hu", "ro", "tr"}


@pytest.mark.parametrize("spoken", sorted(_TEXTS))
def test_a_text_is_never_taken_for_its_neighbour(tmp_path: Path, spoken: str) -> None:
    """Czech was read as Polish: a language that is answered is the text's own, and one that is not is unknown."""
    (tmp_path / "one.srt").write_bytes(_srt(_TEXTS[spoken]))
    assert languages_said([tmp_path / "one.srt"]) == ((spoken,) if spoken in _ANSWERED else ())


@pytest.mark.parametrize(
    ("one", "other"),
    [("cs", "sk"), ("sk", "pl"), ("cs", "pl"), ("es", "pt"), ("es", "it"), ("es", "ca"), ("da", "no"), ("no", "sv")]
    + [("da", "sv"), ("nl", "de"), ("hr", "sr")],
)
def test_a_text_in_two_neighbours_is_neither(tmp_path: Path, one: str, other: str) -> None:
    """As much of the one as of the other: no margin, no language."""
    (tmp_path / "one.srt").write_bytes(_srt(f"{_TEXTS[one]} {_TEXTS[other]}"))
    assert languages_said([tmp_path / "one.srt"]) == ()


def test_one_word_said_again_is_one_proof(tmp_path: Path) -> None:
    """« av » alone tells Norwegian from Danish here, however often the line comes back."""
    shared = (
        "Jeg er ikke her, og det er på en til i den for vi har du et med av som skal"  # french-ok: an invented line
    )
    (tmp_path / "one.srt").write_bytes(_srt(shared))
    assert languages_said([tmp_path / "one.srt"]) == ()
