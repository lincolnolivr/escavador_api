from escavador_toolkit import ProcessFilters


def test_accent_and_exclusion():
    filters = ProcessFilters(type_include=("reclamacao",),
                             involved_exclude=("Empresa X",))
    assert filters.matches(involved="Pessoa", type="Reclamação", description="")
    assert not filters.matches(involved="Empresa X", type="Reclamação", description="")


def test_or():
    filters = ProcessFilters(type_include=("civil",),
                             description_include=("contrato",), operator="or")
    assert filters.matches(involved="", type="outro", description="Contrato")
