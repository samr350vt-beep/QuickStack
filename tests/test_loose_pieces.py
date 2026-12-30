"""A fixture whose inner components aren't grounded stays behind when its outer component moves."""

import types
import unittest

from tests.standin import FusionStandIn

NS = types.SimpleNamespace


def comp(name, *occs, joints=(), groups=()):
    return NS(id=name, name=name, occurrences=list(occs), joints=list(joints), asBuiltJoints=[],
              rigidGroups=[NS(occurrences=g) for g in groups])


def occ(name, component=None, pinned=False):
    return NS(name=name, component=component or comp(name), isGrounded=False, isGroundToParent=pinned)


class Inside(object):
    """A component inside another one, where Fusion refuses to answer isGrounded."""
    def __init__(self, name, pinned):
        self.name, self.component, self.isGroundToParent = name, comp(name), pinned

    @property
    def isGrounded(self):
        raise RuntimeError('3 : isGrounded property is not available for the occurence of a sub component.')


class Loose(FusionStandIn):
    def test_fusion_refuses_isGrounded_inside_a_component(self):
        inner = comp('fixture', Inside('Base:1', True), Inside('Pin:1', False))
        self.assertEqual(self.loose(comp('root', occ('fixture:1', inner, pinned=True))), ['Pin:1'])

    def loose(self, root):
        return self.load('fusion_register').loose_occurrences(NS(rootComponent=root))

    def test_inside_a_grounded_component(self):
        inner = comp('fixture', occ('Base:1'), occ('Clamp:1', pinned=True))
        self.assertEqual(self.loose(comp('root', occ('fixture:1', inner, pinned=True))), ['Base:1'])

    def test_all_grounded(self):
        inner = comp('fixture', occ('Base:1', pinned=True))
        self.assertEqual(self.loose(comp('root', occ('fixture:1', inner, pinned=True))), [])

    def test_joint_and_rigid_group_hold(self):
        base, clamp, screw, stray = occ('Base:1', pinned=True), occ('Clamp:1'), occ('Screw:1'), occ('Stray:1')
        inner = comp('fixture', base, clamp, screw, stray, groups=[[base, clamp]],
                     joints=[NS(occurrenceOne=screw, occurrenceTwo=base)])
        self.assertEqual(self.loose(comp('root', occ('fixture:1', inner, pinned=True))), ['Stray:1'])

    def test_joint_to_a_part_inside_holds_the_component(self):
        for pinned, want in ((True, []), (False, ['Adapter:1'])):
            base, part = occ('Body:1', pinned=True), occ('Part:1', pinned=pinned)
            adapter = occ('Adapter:1', comp('adapter', part))
            proxy = occ('Part:1', pinned=pinned)
            proxy.assemblyContext = adapter
            root = comp('root', base, adapter, joints=[NS(occurrenceOne=proxy, occurrenceTwo=base)])
            self.assertEqual(self.loose(root), want)

    def test_rigid_group_with_nothing_grounded_is_loose(self):
        a, b = occ('A:1'), occ('B:1')
        self.assertEqual(self.loose(comp('root', a, b, groups=[[a, b]])), ['A:1', 'B:1'])


class LeftBehind(FusionStandIn):
    def test_names_the_ones_that_stayed(self):
        st, X = self.load('fusion_stack'), self.load('xform')

        def piece(z, children):
            m = X.trans((0, 0, z))
            return NS(name='x', transform2=NS(asArray=lambda: [v for r in m for v in r],
                                              getCell=lambda r, c: m[r][c]), childOccurrences=children)

        def child(name, z):
            c = piece(z, [])
            c.name = name
            return c
        before = st._inside(piece(0, [child('Base:1', 0), child('Pin:1', 1)]))
        after = st._inside(piece(8.7, [child('Base:1', 0), child('Pin:1', 9.7)]))
        self.assertEqual(st._left_behind(before, after), ['Base:1'])
        self.assertEqual(st._left_behind(before, before), [])


if __name__ == '__main__':
    unittest.main()
