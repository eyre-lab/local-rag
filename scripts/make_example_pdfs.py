"""Generate self-authored English PDF demos with unembedded PDF base fonts.

Optional dependency: pip install -e ".[pdf-examples]".
These public-release fixtures replace the historical system-font PDFs; historical
model results are unchanged and do not measure the replacement fixtures.
"""
import argparse
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_REVISION = 'public-english-base14-v1'
MANUALS = {
    'v1': [
        ('Scope and version',
         'AsterQueue v1 is a fictional, self-authored technical manual for a local RAG demonstration. '
         'It does not describe a commercial product. These defaults apply only to v1; use the v2 '
         'manual for v2 settings. Sources, versions and physical PDF pages must remain distinguishable.'),
        ('Retry settings',
         'In v1, retry.max_retries counts additional retries after the first execution. The default '
         'is 3, so a task can execute at most 4 times. Setting the value to 0 disables retries. '
         'The allowed integer range is 0 through 10; invalid values stop startup with E_CONFIG_101. '
         'After success or exhaustion the worker stops retrying; final failures enter the dead-letter '
         'queue. Restart the worker after changing this setting; it affects tasks claimed after restart.'),
        ('Timeout settings',
         'worker.timeout_seconds is the timeout for one task execution. The v1 default is 30 seconds. '
         'The allowed range is 1 through 300 integer seconds. Each attempt has its own timer. A timeout '
         'counts as a failure, after which the retry settings decide whether to execute again. This '
         'setting does not limit queue waiting time or the cumulative duration of all retries. '
         'Configure external clients with their own timeouts and restart the worker after a change.'),
        ('Backoff strategy',
         'In v1, retry.delay_seconds defaults to 2 seconds. Retries use the same fixed delay after '
         'each failed attempt finishes; execution time is not included in that delay. The allowed '
         'integer range is 0 through 60. Version v1 has no exponential-backoff switch and no random '
         'jitter parameter. Changing the delay does not change the maximum execution count. During '
         'persistent failures, inspect the dead-letter queue and reduce worker concurrency if needed.'),
        ('Idempotency and redelivery',
         'task.idempotency_key deduplicates enqueue operations for 24 hours after the first successful '
         'enqueue. Keys use full, case-sensitive string comparison. Without a key, enqueue deduplication '
         'is disabled. Delivery is at least once: a worker that exits before acknowledgement can cause '
         'redelivery. Enqueue deduplication does not guarantee idempotent business operations or '
         'exactly-once execution. Protect external side effects with an application-level unique key.'),
        ('Local deployment',
         'Start one service and then one worker: asterqueue server --config config.yaml followed by '
         'asterqueue worker --config config.yaml. server.host defaults to 127.0.0.1 and server.port '
         'defaults to 7301. Use asterqueue status and wait for ready before submitting a test task. '
         'Relative storage paths are resolved from the configuration file directory; check them '
         'again after moving the configuration.'),
        ('Troubleshooting',
         'E_CONN_001 means the worker cannot connect to the service. Check that the service is running '
         'and confirm its address and port. E_CONFIG_101 indicates an invalid retry-count range, not '
         'a network failure. asterqueue deadletters list shows task IDs and final errors. After fixing '
         'the cause, asterqueue deadletters replay TASK_ID creates a new execution record. Remove '
         'credentials and personal fields from diagnostic logs. This manual defines no log-upload service.'),
    ],
    'v2': [
        ('Scope and version',
         'AsterQueue v2 is a fictional, self-authored technical manual for a local RAG demonstration. '
         'Version v2 changes retry counting and the default timeout. Always identify the version '
         'before applying a default. Cross-version comparisons require evidence from both manuals; '
         'a value in v1 is not evidence for the v2 default.'),
        ('Retry settings',
         'In v2, retry.max_attempts counts all executions, including the first. The default is 5, '
         'so there can be 4 additional retries. Set it to 1 to execute only the first attempt. '
         'The allowed integer range is 1 through 12; invalid values report E_CONFIG_202. A task '
         'stops after success or the total-attempt limit; final failures enter the dead-letter queue. '
         'Restart the worker after changing this setting. Unlike v1, this is a total execution count.'),
        ('Migration and removed configuration',
         'Version v2 removes retry.max_retries. If that old key appears, startup fails with '
         'E_CONFIG_201; the service neither silently ignores it nor converts it automatically. '
         'To preserve the old maximum execution count, set retry.max_attempts to the old value '
         'plus 1. For example, old value 3 becomes total attempts 4. To adopt the new default, '
         'remove the old key and use total attempts 5. Back up the configuration, restart the '
         'worker and submit a test task to inspect the attempt count.'),
        ('Timeout settings',
         'worker.timeout_seconds is the timeout for one task execution. The v2 default is 20 seconds. '
         'The allowed range remains 1 through 300 integer seconds. Each attempt has a separate '
         'timer; timeout counts as a failure and the total-attempt limit decides whether to retry. '
         'It does not limit queue waiting time or the cumulative duration of all attempts. If '
         'migration requires the old 30-second window, explicitly set 30 instead of relying on '
         'the v1 default. Set external client timeouts separately and restart the worker after a change.'),
        ('Backoff strategy',
         'Version v2 uses exponential backoff. retry.base_delay_seconds defaults to 1 and '
         'retry.max_delay_seconds defaults to 8. The first four retry delays are 1, 2, 4 and '
         '8 seconds. Delays start when the previous attempt finishes and exclude execution time. '
         'There is no random jitter in this demo. Both settings must be positive integers and '
         'the maximum cannot be smaller than the base. Backoff does not change the attempt limit.'),
        ('Idempotency and redelivery',
         'task.idempotency_key deduplicates enqueue operations for 48 hours in v2, measured from '
         'the first successful enqueue. Keys are full, case-sensitive strings; without the key '
         'there is no enqueue deduplication. Delivery remains at least once. A worker that exits '
         'before acknowledgement can cause redelivery. The handler must make external side effects '
         'idempotent with a business unique key. A longer deduplication window does not imply '
         'exactly-once execution.'),
        ('Local deployment and troubleshooting',
         'Start asterqueue server --config config.yaml and then asterqueue worker --config config.yaml. '
         'server.host defaults to 127.0.0.1 and server.port to 7302. Wait for ready from asterqueue '
         'status before submitting a task. E_CONN_001 indicates a service connection failure: '
         'check the service, address and port. E_CONFIG_201 requires removal of the old retry key. '
         'Inspect asterqueue deadletters list and use asterqueue deadletters replay TASK_ID after '
         'fixing the cause. Diagnostic logs should omit credentials and personal fields.'),
    ],
}


class Manual(SimpleDocTemplate):
    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph) and flowable.style.name == 'Chapter':
            key = f'page-{self.page}'
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(flowable.getPlainText(), key, 0)


def deterministic_canvas(*args, **kwargs):
    kwargs['invariant'] = 1
    return Canvas(*args, **kwargs)


def generate(version, target):
    """Write one section per physical page with standard, unembedded fonts."""
    title = 'AsterQueue ' + version
    chapter = ParagraphStyle('Chapter', fontName='Helvetica-Bold', fontSize=17, leading=25,
                             textColor=colors.HexColor('#183c59'), spaceAfter=24)
    body = ParagraphStyle('Body', fontName='Helvetica', fontSize=11, leading=20, spaceAfter=14)
    story = []
    for number, (heading, content) in enumerate(MANUALS[version]):
        if number:
            story.append(PageBreak())
        story.append(Paragraph(escape(f'{title} / {number:02d} {heading}'), chapter))
        story.append(Paragraph(escape(content), body))
        story.append(Spacer(1, 10))

    def footer(canvas, doc):
        canvas.setFont('Helvetica', 9)
        canvas.setFillColor(colors.HexColor('#5b7080'))
        canvas.drawString(48, 28, f'{title} - self-authored public demo')
        canvas.drawRightString(A4[0]-48, 28, f'PDF page {doc.page}')

    Manual(str(target), pagesize=A4, rightMargin=48, leftMargin=48, topMargin=56,
           bottomMargin=50, title=title, author='Traceable Local RAG contributors',
           subject=FIXTURE_REVISION).build(story, onFirstPage=footer, onLaterPages=footer,
                                          canvasmaker=deterministic_canvas)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT/'examples/pdf')
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for version in ('v1', 'v2'):
        target = args.output_dir / f'asterqueue-{version}.pdf'
        generate(version, target)
        print(target)


if __name__ == '__main__':
    main()
