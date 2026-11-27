"""Source-supported summaries; ambiguous relations stay as readable originals."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from assignment_workflow import actionable_requirements

class SourceGold(unittest.TestCase):
    def test_astra_notebook_is_input_not_second_output(self):
        text='Submit the PDF of your completed notebook to Canvas. Include your method and two result figures. Do not submit the dataset. This is an individual assignment.'
        result=actionable_requirements(text)
        self.assertEqual([o['label'] for o in result['outputs']],['PDF'])
        self.assertTrue(all(q in text for o in result['outputs'] for q in o['evidence']))

    def test_semantic_gold_uncertainty_returns_original(self):
        cases=[
            'Submit either PDF or DOCX, not both.',
            'Submit one of PDF/DOCX.',
            'Submit PDF or a notebook.',
            'Do not submit the dataset.',
            'Read the paper. No upload is required.',
            'Complete the notebook, export it as PDF and submit the PDF.',
            '完成 notebook 后导出 PDF 提交。',
            'Use the dataset to generate a report and upload it.',
            'Upload two alternative formats: PDF / DOCX.',
            'Submit the PDF, not the notebook.',
            '<p>Do not submit the following:</p><ul><li>dataset.csv</li></ul>',
            '<p>Submit one of the following:</p><ul><li>PDF</li><li>DOCX</li></ul>',
        ]
        for text in cases:
            with self.subTest(text=text):
                result=actionable_requirements(text)
                self.assertEqual(result['outputs'],[])
                self.assertTrue(result['original_text'])
                self.assertEqual(result['status'],'SOURCE_TEXT')

    def test_explicit_independent_outputs_and_separate_prohibition(self):
        for text,expected in [
            ('Submit a PDF exported from your notebook.',['PDF']),
            ('Submit report.pdf and code.zip.',['report.pdf','code.zip']),
            ('Submit the PDF. Also submit the notebook.',['PDF','Notebook']),
            ('提交 PDF 文件。',['PDF']),
        ]:
            with self.subTest(text=text):
                r=actionable_requirements(text)
                self.assertEqual([o['label'] for o in r['outputs']],expected)
                for o in r['outputs']:
                    for q in o['evidence']:self.assertIn(q,text)

    def test_creation_or_attachments_are_not_submission_outputs(self):
        for source in ['Create a notebook and read paper.pdf.',
                       '<a href="/files/1">report.pdf</a><a href="/files/2">data.csv</a>',
                       'Save your notebook as work.ipynb.']:
            self.assertEqual(actionable_requirements(source)['outputs'],[])

if __name__=='__main__':unittest.main()
