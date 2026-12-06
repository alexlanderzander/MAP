"""Exercise the pilot apartment at its surveyed orientation and doorway."""

import unittest

import mesh
import neighbors
from source import DEFAULT_SOURCE, load_building


class ApartmentFit(unittest.TestCase):
    def test_walkable_furnished_ground_floor(self):
        building = load_building()
        snapshot = DEFAULT_SOURCE.with_name(building['id'] + '-neighbors.json')
        context = neighbors.read_context(building, snapshot)
        building['neighbor_footprints'] = [n['rings'][0] for n in context['neighbors']]
        model, metrics = mesh.prepare(building, {'facade_rgb': [196,184,160], 'bay_width_m': 3.1})
        interior = [s for s in model['visualSurfaces'] if s.get('interiorDetail')]
        self.assertTrue({'floor', 'ceiling', 'interior lining', 'partition', 'sofa seat', 'sink bowl',
                         'bed frame', 'writing desk', 'paper mount'}.issubset({s['kind'] for s in interior}))
        self.assertTrue({'parquet', 'paint', 'wood', 'fabric', 'tile', 'stone'}.issubset({s.get('detailFinish') for s in interior}))
        self.assertGreaterEqual(metrics['central_passage_m'], 1.2)
        self.assertGreater(metrics['moving_hardware_clearance_m'], 0)
        self.assertGreater(metrics['unreserved_floor_m2'], 0)
        self.assertTrue(model['interior']['lootSlots'])
