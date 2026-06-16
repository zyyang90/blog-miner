"""脱敏模块测试。"""

from __future__ import annotations

import pytest

from ai_session_miner.anonymizer import (
    ProprietaryTerms,
    SensitiveDataLeak,
    assert_clean,
    desensitize_text,
    desensitize_value,
)


class TestRegexRules:
    def test_api_key_redacted(self) -> None:
        text = "key is sk-abc123def456789012345678901234567890"
        assert "<API_KEY>" in desensitize_text(text)
        assert "sk-" not in desensitize_text(text)

    def test_email_redacted(self) -> None:
        text = "contact zyyang@taosdata.com or hrchen@tdengine.com"
        out = desensitize_text(text)
        assert out.count("<EMAIL>") == 2
        assert "taosdata.com" not in out
        assert "tdengine.com" not in out

    def test_ip_redacted(self) -> None:
        text = "server at 192.168.1.100 and 10.0.0.1"
        out = desensitize_text(text)
        assert out.count("<IP>") == 2

    def test_company_domain_redacted(self) -> None:
        text = "see https://docs.taosdata.com and https://www.tdengine.com"
        out = desensitize_text(text)
        assert "<INTERNAL_DOMAIN>" in out
        assert "taosdata.com" not in out
        assert "tdengine.com" not in out

    def test_internal_domain_with_subdomain_redacted(self) -> None:
        text = "use api.internal.corp or db.local"
        out = desensitize_text(text)
        # 完整域名整体替换
        assert "<INTERNAL_DOMAIN>" in out
        assert "internal.corp" not in out
        assert "db.local" not in out

    def test_bare_local_not_redacted(self) -> None:
        """回归用例：local-command-caveat 中的裸词 local 不应被误脱敏。"""
        text = "<local-command-caveat>Caveat: local commands only.</local-command-caveat>"
        out = desensitize_text(text)
        assert out == text
        assert "<INTERNAL_DOMAIN>" not in out

    def test_password_secret_redacted(self) -> None:
        text = "password=SuperSecret123 secret=abc"
        out = desensitize_text(text)
        assert "password=<SECRET>" in out
        assert "secret=<SECRET>" in out
        assert "SuperSecret123" not in out

    def test_sensitive_key_redacted(self) -> None:
        obj = {"api_key": "abc123", "token": "xyz", "normal": "keep"}
        out = desensitize_value(obj)
        assert out["api_key"] == "<REDACTED>"
        assert out["token"] == "<REDACTED>"
        assert out["normal"] == "keep"

    def test_image_block_replaced(self) -> None:
        obj = {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo" * 100},
        }
        out = desensitize_value(obj)
        assert out == {"type": "image", "source": "<IMAGE>"}

    def test_no_greedy_token_regex(self) -> None:
        """base64 / SHA / 无连字符 UUID 不应被误伤。"""
        sha = "commit 3cb98cb1a36a02ff1404bceb64c623f4b9daf0ce"
        uuid_no_dash = "deadbeef1234567890abcdef12345678"
        out_sha = desensitize_text(sha)
        out_uuid = desensitize_text(uuid_no_dash)
        assert out_sha == sha
        assert out_uuid == uuid_no_dash


class TestProprietaryTerms:
    def test_term_replacement(self) -> None:
        terms = ProprietaryTerms(["taos-xservice", "pspace-repair"])
        text = "taos-xservice is used for pspace-repair"
        out = terms.desensitize_text(text)
        assert out == "<TERM> is used for <TERM>"

    def test_case_insensitive(self) -> None:
        terms = ProprietaryTerms(["Taos-Xservice"])
        text = "use taos-xservice now"
        out = terms.desensitize_text(text)
        assert out == "use <TERM> now"

    def test_longer_term_priority(self) -> None:
        terms = ProprietaryTerms(["taos", "taos-xservice"])
        text = "taos-xservice is built on taos"
        out = terms.desensitize_text(text)
        assert out == "<TERM> is built on <TERM>"


class TestAssertClean:
    def test_clean_value_passes(self) -> None:
        assert_clean("this is clean text")

    def test_email_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("contact zyyang@taosdata.com")

    def test_company_domain_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("see docs.taosdata.com")

    def test_api_key_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("key sk-abc12345678901234567890")

    def test_ip_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("server 192.168.1.1")

    def test_generic_email_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("contact someone@example.com")

    def test_password_residue_raises(self) -> None:
        with pytest.raises(SensitiveDataLeak):
            assert_clean("password=SuperSecret123")

    def test_proprietary_term_residue_raises(self) -> None:
        terms = ProprietaryTerms(["taos-xservice"])
        with pytest.raises(SensitiveDataLeak):
            assert_clean("use taos-xservice", terms)
