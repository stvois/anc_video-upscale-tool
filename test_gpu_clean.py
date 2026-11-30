"""Run with precision/Scripts/python.exe after CUDA setup."""
import unittest
import torch
from gpu_clean import clean, glow_color_mask


@unittest.skipUnless(torch.cuda.is_available(), 'NVIDIA CUDA required')
class GPUCleanupTests(unittest.TestCase):
    def test_standalone_modes_do_not_apply_the_other_effect(self):
        torch.manual_seed(11)
        image = torch.rand((1,3,128,128), device='cuda') * .005 + .1
        image[:,0,:,64:] += .1
        image[:,1,:,64:] += .5
        image[:,2,:,64:] += .7
        shadow = clean(image, 'balanced', 0, mode='shadow')
        glow = clean(image, 'balanced', 0, mode='glow')
        self.assertTrue(torch.equal(shadow[:,:,:,88:112], image[:,:,:,88:112]))
        self.assertTrue(torch.equal(glow[:,:,:,16:40], image[:,:,:,16:40]))
        self.assertGreater((shadow[:,:,:,16:40]-image[:,:,:,16:40]).abs().max().item(), 0)
        self.assertGreater((glow[:,:,:,88:112]-image[:,:,:,88:112]).abs().max().item(), 0)
        for mode in ('shadow', 'glow', 'combined'):
            self.assertTrue(torch.equal(clean(image, 'balanced', 100, mode=mode), image))

    def test_color_gates_match_requested_colors(self):
        samples = {'blue': (.1,.7,.9), 'red': (.9,.3,.1), 'yellow': (.9,.8,.1),
                   'magenta': (.8,.1,.9), 'all': (.8,.8,.8)}
        neutral = torch.full((1,3,1,1), .5, device='cuda')
        for name, rgb in samples.items():
            with self.subTest(color=name):
                image = torch.tensor(rgb, device='cuda').reshape(1,3,1,1)
                self.assertGreater(glow_color_mask(image, name).item(), .5)
                if name != 'all':
                    self.assertEqual(glow_color_mask(neutral, name).item(), 0)

    def test_cyan_stripes_smoothed_while_thin_white_edge_is_retained(self):
        image = torch.zeros((1, 3, 128, 128), device='cuda')
        image[:, 0] = .2
        image[:, 1] = .6
        image[:, 2] = .8
        stripe = torch.sin(torch.arange(128, device='cuda') * .45) * .025
        image += stripe.view(1, 1, 1, -1)
        image[:, :, :, 64] = 1
        result = clean(image, 'balanced', 0)
        self.assertLess(result[:, :, :, 10:50].var(dim=-1).mean().item(),
                        image[:, :, :, 10:50].var(dim=-1).mean().item())
        self.assertTrue(torch.equal(result[:, :, :, 64], image[:, :, :, 64]))

    def test_original_retention_and_bright_neutral_protection(self):
        torch.manual_seed(7)
        image = torch.rand((1, 3, 64, 64), device='cuda') * .02 + .1
        image[:, :, :, 40:] = .7
        self.assertTrue(torch.equal(clean(image, 'balanced', 100), image))
        result = clean(image, 'balanced', 0)
        self.assertTrue(torch.equal(image[:, :, :, 48:], result[:, :, :, 48:]))
        self.assertLess(result[:, :, :, :24].var().item(), image[:, :, :, :24].var().item())
        self.assertEqual(result.dtype, torch.float32)
        self.assertTrue(torch.isfinite(result).all().item())


if __name__ == '__main__':
    unittest.main()
