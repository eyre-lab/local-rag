"""Public PDF demos preserve page facts and do not embed system fonts."""
from pathlib import Path

import fitz
import pytest

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('version,pages,timeout_page,default',[
    ('v1',7,3,'30'),('v2',7,4,'20'),
])
def test_public_pdf_has_expected_positions_facts_and_only_unembedded_base_fonts(version,pages,timeout_page,default):
    with fitz.open(ROOT/'examples/pdf'/f'asterqueue-{version}.pdf') as pdf:
        assert pdf.page_count == pages
        assert len(pdf.get_toc()) == pages
        assert 'Timeout settings' in pdf.get_toc()[timeout_page-1][1]
        assert pdf.get_toc()[timeout_page-1][2] == timeout_page
        text=pdf[timeout_page-1].get_text()
        assert 'worker.timeout_seconds' in text
        assert f'default is {default} seconds' in ' '.join(text.split())
        all_text=' '.join(page.get_text() for page in pdf)
        assert 'E_CONN_001' in all_text
        assert ('E_CONFIG_101' if version=='v1' else 'E_CONFIG_201') in all_text
        for page in pdf:
            assert page.get_text().isascii()
            for font in page.get_fonts():
                assert font[3] in {'Helvetica','Helvetica-Bold'}
                assert pdf.extract_font(font[0])[3] == b''
