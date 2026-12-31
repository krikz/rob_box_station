"""Марка и двигатель по номеру кузова: только то, что в нём и вправду написано."""

import car_kit  # noqa: F401  (путь к scripts)
import pytest
import station_vin


@pytest.mark.parametrize("number, make, litres", [
    ("XTA21099", "Lada", 0.0), ("Z94CB41A", "Hyundai", 0.0), ("ZZZ00000", "", 0.0), ("", "", 0.0),
    ("Z8T4C5FS", "Peugeot или Citroen", 1.6), ("Z8TNDNFP", "Peugeot или Citroen", 1.6),
    ("Z8TXTCW5", "Mitsubishi", 0.0), ("Z8T4D9HR", "Peugeot или Citroen", 0.0),  # дизель: расход по воздуху не посчитать
    ("VF34CNFU", "Peugeot", 1.6), ("VF7LCRFJ", "Citroen", 2.0), ("WVWZZZ5F", "Volkswagen", 0.0)])
def test_what_the_body_number_says(number, make, litres):
    """30.12: машина калужской сборки с французским мотором записалась «Мицубиси» — там собирали все три марки."""
    assert station_vin.known(number) == (make, litres)
