from karton_motion.privacy.text import find_private, redact, redact_tree


def test_export_redacts_contacts_cards_secrets_without_losing_negation():
    source = "Не отправляй alice@example.test. Карта 4111 1111 1111 1111; phone +1 (202) 555-0147."
    output = redact(source)
    assert output.startswith("Не отправляй [СКРЫТО].")
    for private in ("alice", "4111", "202", "555"):
        assert private not in output
    assert {item.kind for item in find_private(source)} >= {"email", "payment_card", "phone_or_identifier"}
    assert "correct-horse" not in redact("password=correct-horse-battery")
    assert "GB82" not in redact("Счёт GB82 WEST 1234 5698 7654 32")


def test_names_require_an_explicit_private_field_and_spoken_email_is_masked():
    assert redact("ФИО: Иван Тестов") == "ФИО: [СКРЫТО]"
    assert redact("alice собака example точка test") == "[СКРЫТО]"
    assert redact("Том не виноват. Цена 1200 рублей. 2026 год. 382.875 с.") == "Том не виноват. Цена 1200 рублей. 2026 год. 382.875 с."


def test_structured_redaction_preserves_numbers_and_hashes():
    source = {"sha256": "a" * 64, "start": 420, "box": [.1, .2, .3, .4],
              "hooks": ["Напиши alice@example.test"], "notes": {"api_key": "api_key=synthetic-only-secret"}}
    result = redact_tree(source)
    assert result["sha256"] == source["sha256"]
    assert result["box"] == source["box"]
    assert "alice" not in str(result) and "synthetic-only-secret" not in str(result)
    assert result["start"] == 420
