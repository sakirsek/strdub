import pytest

from strdub.textnorm import fold_case, normalize, number, ordinal

TURKISH = {
    "2024 yılında 3,5 milyon kişi izledi.": "iki bin yirmi dört yılında üç virgül beş milyon kişi izledi.",
    "Fiyat %20 arttı, $15 oldu.": "Fiyat yüzde yirmi arttı, on beş dolar oldu.",
    "Saat 14:30'da 1. sınıflar 2.000 kitap aldı.": "Saat on dört otuzda birinci sınıflar iki bin kitap aldı.",
    "4. bölüm ve 1990'larda 0,05 oranı.": "dördüncü bölüm ve bin dokuz yüz doksanlarda sıfır virgül sıfır beş oranı.",
    "100 metre, 1000 adım, 1001 gece, 21 gün.": "yüz metre, bin adım, bin bir gece, yirmi bir gün.",
}


@pytest.mark.parametrize("src,want", TURKISH.items())
def test_turkish(src, want):
    assert normalize(src, "tr") == want


def test_numbers():
    assert number(0) == "sıfır"
    assert number(-7) == "eksi yedi"
    assert number(1_000_000) == "bir milyon"
    assert ordinal(2) == "ikinci"
    assert ordinal(40) == "kırkıncı"


def test_other_languages_pass_through():
    # XTTS and Piper read numbers themselves in other languages: only whitespace is tidied.
    assert normalize("Es  kostet 15 $.", "de") == "Es kostet 15 $."
    assert normalize("価格は 15 ドル", "ja") == "価格は 15 ドル"


def test_fold_case():
    assert fold_case("IŞIK İzmir", "tr") == "ışık izmir"
    assert fold_case("IŞIK İzmir", "en") == "işik i̇zmir"
