import unittest
from decimal import Decimal as D
from engine import book, decide, exit_plan

def holding(*trades):
    return book([("2026-01-01", "TEST", side, qty, price, fee, str(i), str(i), "v", "1")
                 for i,(side,qty,price,fee) in enumerate(trades)], "2026-01-02")

class PositionTest(unittest.TestCase):
    def setUp(self):
        self.b = holding(("BUY", 5, 110, 1), ("BUY", 10, 95, 2))
        self.stock = ("Y",5,25,D(30),25)
        self.c = dict(fee=D(2), sell="Y", higher="Y", pause="Y")
    def signal(self, price):
        return decide(self.c, self.stock, self.b, [], D(price), None,
                      0,0,0,0,"2026-01-03")
    def test_seven(self):
        self.assertEqual(exit_plan(self.b,self.stock,2,D("105.2")), (7,33,D("102.34")))
        self.assertEqual(self.signal("105.2"),("SELL","Net target",33))
        self.assertEqual(self.signal("102.33")[0],"WAIT")
        self.assertEqual(exit_plan(self.b,self.stock,2,D("102.34"))[0],15)
        self.assertEqual(exit_plan(self.b,self.stock,2,D("132.2"))[0],1)
        self.assertEqual(exit_plan(self.b,self.stock,2,D("104.2"))[:2],(8,30))
    def test_blocks(self):
        self.b["last"]=D(103)
        self.assertEqual(self.signal("103")[0],"WAIT")
        self.c["sell"]="N"
        self.assertEqual(self.signal("104")[0],"WAIT")
    def test_cheap_first(self):
        self.b=holding(("BUY",5,70,0),("BUY",10,115,0))
        self.assertEqual(self.signal("100")[0],"WAIT")
    def test_remaining(self):
        self.b=holding(("BUY",5,110,1),("BUY",10,95,2),("SELL",7,105,1))
        self.assertEqual(exit_plan(self.b,self.stock,2,D("105.2"))[:2],(7,33))
        self.assertEqual(self.b["cost"],D("761.6"))
        self.b=holding(("BUY",2,100,0),("SELL",2,120,1),("BUY",3,80,1))
        self.assertEqual(exit_plan(self.b,self.stock,2,D("91"))[:2],(3,30))
    def test_caps(self):
        self.assertEqual(exit_plan(holding(),self.stock,2,100),(0,None,None))
        self.stock=("Y",5,5,D(30),25)
        self.assertEqual(self.signal("105.20")[0],"WAIT")
    def test_minimality(self):
        for cents in range(10000,13500):
            bid=D(cents)/100
            q,net,_=exit_plan(self.b,self.stock,2,bid)
            self.assertEqual(q,next((n for n in range(1,16) if (bid-D("100.2"))*n-2>=30),0))
