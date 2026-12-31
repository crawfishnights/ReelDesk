"""An offline scheduling walkthrough. No account, personal library or network."""
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import desk
import outbox
from test_desk import sample


def expect(actual, expected):
    if actual != expected:
        raise RuntimeError(f'Expected {expected!r}, got {actual!r}')


def exercise(home, lose_reply):
    library = desk.Library(home)
    clip = sample()
    slot = (datetime.now(timezone.utc)+timedelta(days=1)).replace(second=0,microsecond=0)
    plan = dict(title='Color study', caption='One second of color',
                account='example', slot=slot.isoformat())
    key = library.save(plan,io.BytesIO(clip),len(clip))
    request = dict(id=key,slot=plan['slot'])
    report = library.run_engine('rehearse',request)
    code = report['review']
    library.run_engine('reserve',dict(request,review=code))
    # Reload from disk before attempting delivery.
    library = desk.Library(home)
    row,due = outbox.preflight(library,code)
    expect(row['caption'],plan['caption'])
    attempts = []

    def simulated_provider(reviewed, data):
        attempts.append(reviewed['id'])
        expect(data,clip)
        if lose_reply:
            raise TimeoutError('Simulated lost reply')
        return 'example_receipt'

    def run(at):
        return outbox.deliver(library,code,plan['account'],simulated_provider,lambda:at)

    expect(run(due-1),'early')
    expect(attempts,[])
    result = run(due)
    expect(result,'uncertain' if lose_reply else 'posted')
    expect(run(due+1),'idle')
    expect(attempts,[key])
    expect(library.snapshot()[0]['state'],result)
    print(f'{result.upper()} | 1 simulated delivery attempt | 0 automatic retries')


if __name__=='__main__':
    print('Offline demo | synthetic clip | simulated clock and provider')
    with TemporaryDirectory() as directory:
        exercise(Path(directory)/'success',False)
        exercise(Path(directory)/'timeout',True)
    print('Both scenarios passed. Temporary libraries closed. Nothing was sent.')
