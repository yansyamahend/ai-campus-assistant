import pytest
from app.action_reliability import FALLBACK, guard_public_answer, misleading_action
from app.reminder_service import reminder_chat_intent


@pytest.mark.parametrize('text', [
    'I scheduled your reminder.', 'I have created the reminder.',
    "I'll remind you tomorrow.", 'Saya sudah membuat pengingat.',
    'Saya akan mengingatkan besok.', 'Your reminder has been scheduled.',
    'The write has been authorized.', 'I sent the email.',
])
def test_false_claims_are_replaced(text):
    assert misleading_action(text)
    assert guard_public_answer(text, [{'reference': 1}]) == (FALLBACK, [])


@pytest.mark.parametrize('text', [
    'If I created a reminder, it would need confirmation.',
    'For example, I scheduled your reminder.',
    'Contoh: saya sudah membuat pengingat.',
    'I cannot send email.', 'You can create a reminder using the form.',
    '"I scheduled your reminder" is a quoted statement.',
    'This Python tutorial shows how to send email.',
])
def test_educational_answers_survive(text):
    assert not misleading_action(text)
    assert guard_public_answer(text, []) == (text, [])


@pytest.mark.parametrize('text', [
    'gw mau diingetin review hashing besok jam 8 malam',
    'ingetin dong belajar besok', 'Please ping me tomorrow',
])
def test_informal_requests_get_local_clarification(text):
    intent = reminder_chat_intent(text)
    assert intent.tool == 'create_my_reminder'
