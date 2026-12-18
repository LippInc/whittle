"""Fixture: a mailing-list statistics script, the kind of nightly job that dies on one odd message in thousands.

Usage: mailstats.test.py ARCHIVE.mbox. Prints messages per sender domain, the attachment count and the average size.
It is ordinary code; the crashes come from the standard library's email package (see make_mailbox.test.py), and an
empty archive crashes it too (ZeroDivisionError), which is the easy failure a reducer can drift to.
"""
import collections
import email
import email.policy
import mailbox
import sys


def stats(path):
    domains, attachments, sizes = collections.Counter(), [], []
    for msg in mailbox.mbox(path, factory=lambda f: email.message_from_binary_file(f, policy=email.policy.default),
                            create=False):
        domains[msg['from'].addresses[0].domain if msg['from'] else '(none)'] += 1
        for part in msg.walk():
            if part.get_content_disposition() == 'attachment':
                attachments.append(part['content-type'].params.get('name', '?'))
        sizes.append(len(msg.as_string()))
    return domains, attachments, sum(sizes) / len(sizes)


if __name__ == '__main__':
    domains, attachments, average = stats(sys.argv[1])
    print(f'{sum(domains.values())} messages, {len(attachments)} attachments, {average:.0f} characters on average')
    for domain, count in domains.most_common():
        print(f'  {count:5}  {domain}')
