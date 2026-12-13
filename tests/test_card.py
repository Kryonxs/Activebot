import unittest
from card import display_rep, mood_for, render, reputation_colors
from PIL import Image
class CardTests(unittest.TestCase):
 def test_boundaries(self):
  for value,mood in [(0,'skull'),(350,'skull'),(351,'rage'),(1000,'cry'),(3000,'sad'),(5000,'doubt'),(7000,'calm'),(10000,'happy'),(12000,'delight')]: self.assertEqual(mood_for(value)[1],mood)
 def test_reputation_colors_follow_mood_groups(self):
  self.assertEqual(reputation_colors(12000)[0],(118,238,156))
  self.assertEqual(reputation_colors(8000)[0],(250,224,104))
  self.assertEqual(reputation_colors(5000)[0],(255,178,98))
  self.assertEqual(reputation_colors(1500)[0],(255,118,118))
  self.assertEqual(reputation_colors(200)[0],(255,96,96))
 def test_frozen_gif(self):
  result=render('user',0,[],frozen=True)
  self.assertEqual(Image.open(result).format,'GIF')
 def test_premium_ignores_low_reputation(self):
  self.assertEqual(display_rep(0,15000,'premium'),15000)
  self.assertEqual(display_rep(0,15000,'vip'),0)
  shown=display_rep(0,15000,'premium')
  self.assertEqual(reputation_colors(shown,15000)[0],(118,238,156))
  self.assertEqual(mood_for(shown,15000)[1],'delight')
