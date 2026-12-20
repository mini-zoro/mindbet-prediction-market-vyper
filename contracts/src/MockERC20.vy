# pragma version ^0.4.0

event Transfer:
    sender: indexed(address)
    receiver: indexed(address)
    value: uint256

event Approval:
    owner: indexed(address)
    spender: indexed(address)
    value: uint256

name: public(String[64])
symbol: public(String[32])
decimals: public(immutable(uint8))
totalSupply: public(uint256)
balanceOf: public(HashMap[address, uint256])
allowance: public(HashMap[address, HashMap[address, uint256]])


@deploy
def __init__(name_: String[64], symbol_: String[32], decimals_: uint8):
    self.name = name_
    self.symbol = symbol_
    decimals = decimals_


@external
def mint(account: address, amount: uint256):
    self.balanceOf[account] += amount
    self.totalSupply += amount
    log Transfer(sender=empty(address), receiver=account, value=amount)


@external
def approve(spender: address, amount: uint256) -> bool:
    self.allowance[msg.sender][spender] = amount
    log Approval(owner=msg.sender, spender=spender, value=amount)
    return True


@external
def transfer(to: address, amount: uint256) -> bool:
    self._transfer(msg.sender, to, amount)
    return True


@external
def transferFrom(from_addr: address, to: address, amount: uint256) -> bool:
    current: uint256 = self.allowance[from_addr][msg.sender]
    assert current >= amount, "allowance"
    if current != max_value(uint256):
        self.allowance[from_addr][msg.sender] = current - amount
    self._transfer(from_addr, to, amount)
    return True


@internal
def _transfer(from_addr: address, to: address, amount: uint256):
    assert self.balanceOf[from_addr] >= amount, "balance"
    self.balanceOf[from_addr] -= amount
    self.balanceOf[to] += amount
    log Transfer(sender=from_addr, receiver=to, value=amount)
