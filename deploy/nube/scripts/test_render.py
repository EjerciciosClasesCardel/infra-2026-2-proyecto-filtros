import tempfile
import unittest
from pathlib import Path
from render import render
from extraer_medicion import extraer


class PruebasNube(unittest.TestCase):
    def test_render(self):
        base = 'us-central1-docker.pkg.dev/proyecto/filtros/'
        t = base + 'trabajador:' + 'a' * 40
        d = base + 'despachador:' + 'a' * 40
        with tempfile.TemporaryDirectory() as temp:
            for n in (1, 3):
                ruta = Path(temp) / str(n)
                render(ruta, t, d, 'gh-123-1', n)
                despliegue = (ruta / 'deployment.yaml').read_text()
                job = (ruta / 'job.yaml').read_text()
                self.assertIn(f'replicas: {n}', despliegue)
                self.assertIn(t, despliegue)
                self.assertEqual(job.count(d), 2)
                self.assertIn(f'name: despachador-gh-123-1-r{n}', job)
                self.assertIn(f'value: "{n}"', job)
                self.assertIn('value: "gke"', job)
                self.assertNotIn(':local', job + despliegue)

    def test_csv(self):
        self.assertEqual(extraer('salida\ngke,3,8,64,2.5\n', 3), ['gke','3','8','64','2.5'])
        for dato in ('gke,1,8,64,2', 'gke,3,8,0,2', 'gke,3,8,64,nan', ''):
            with self.assertRaises(ValueError):
                extraer(dato, 3)


if __name__ == '__main__':
    unittest.main()
