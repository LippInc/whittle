"""Fixture: writes a synthetic mailing-list archive (mbox) with two real CPython email bugs planted in it.

Usage: make_mailbox.test.py OUT.mbox [MESSAGES]   (default 1000 messages, 1,163,446 bytes; the same bytes every time)

Everyone in it is made up (userNNN at example domains): a real archive would republish real people's mail.
Planted, each in one message among hundreds of ordinary ones:
- gh-159621, at 40 %: a To header with a long address followed by an empty comment, `()`. Re-serialising the
  message (as_string) raises IndexError in email._header_value_parser.startswith_fws.
- gh-151857, at 70 %: an attachment whose Content-Type ends in a bare `name*`. Reading its parameters raises
  IndexError in email._header_value_parser.get_parameter.
Both reproduce on Python 3.9 to 3.13 (checked 2026-12-18); see https://github.com/python/cpython/issues/159621
and https://github.com/python/cpython/issues/151857.
"""
import random
import sys

WORDS = ('release build test patch review merge branch commit docs cache index parser config deploy server client '
         'error fix bug issue thread reply thanks agree tomorrow meeting draft version update support').split()


def body(rng, lines):
    return ''.join(' '.join(rng.choice(WORDS) for _ in range(rng.randint(4, 12))).capitalize() + '.\n'
                   for _ in range(lines))


def message(rng, n, total):
    sender, domain = f'user{rng.randint(1, 400)}', rng.choice(['example.com', 'example.org', 'example.net'])
    to = 'dev-list@example.org'
    if n == int(total * 0.4):  # gh-159621
        to = 'a' * 50 + '@example.com,()b@example.com'
    headers = (f'From: {sender} <{sender}@{domain}>\nTo: {to}\nSubject: Re: {rng.choice(WORDS)} {rng.choice(WORDS)}'
               f' #{n}\nDate: Mon, {1 + n % 28:02} Dec 2026 {n % 24:02}:{n % 60:02}:00 +0000\n'
               f'Message-ID: <{n}.{rng.randint(10**5, 10**6)}@{domain}>\nMIME-Version: 1.0\n')
    if n % 5 and n != int(total * 0.7):
        return headers + 'Content-Type: text/plain; charset="utf-8"\n\n' + body(rng, rng.randint(5, 30))
    name = 'name*' if n == int(total * 0.7) else f'name="{rng.choice(WORDS)}-{n}.txt"'  # gh-151857
    return (headers + f'Content-Type: multipart/mixed; boundary="b{n}"\n\n--b{n}\nContent-Type: text/plain\n\n'
            + body(rng, rng.randint(3, 10)) + f'--b{n}\nContent-Type: text/plain; {name}\n'
            + 'Content-Disposition: attachment\n\n' + body(rng, rng.randint(2, 6)) + f'--b{n}--\n')


def mailbox(total):
    rng = random.Random(2026)
    return ''.join(f'From user@example.com Mon Dec 14 10:00:00 2026\n{message(rng, n, total)}\n' for n in range(total))


if __name__ == '__main__':
    with open(sys.argv[1], 'w', encoding='utf-8', newline='\n') as f:
        f.write(mailbox(int(sys.argv[2]) if len(sys.argv) > 2 else 1000))
