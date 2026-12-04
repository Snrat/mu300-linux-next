package adb

import (
	"time"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/fault"
)

// Connected is the answer of Connect and Disconnect (transport.Adb.connect, disconnect).
type Connected struct {
	Endpoint string   `json:"endpoint"`
	State    string   `json:"state,omitempty"`
	Devices  []Device `json:"devices"`
}

// Connect attaches the wireless ADB device at ADDRESS (validated by Endpoint; nil or another type is not
// an address) and requires it in the device list afterwards.
func (c *Client) Connect(address any) (Connected, error) {
	text, ok := address.(string)
	if !ok {
		return Connected{}, fault.New(fault.Invalid, "Enter an address such as 192.168.0.1:5555 / 请输入地址，例如 192.168.0.1:5555")
	}
	endpoint, err := Endpoint(text)
	if err != nil {
		return Connected{}, err
	}
	if _, err := c.Call(15*time.Second, true, "connect", endpoint); err != nil {
		if fault.Of(err) == fault.CommandTimeout {
			return Connected{}, fault.New(fault.Connection, "Wireless ADB connection timed out; check the address, network and device debugging / 无线 ADB 连接超时，请检查地址、网络和设备调试设置")
		}
		return Connected{}, err
	}
	devices, err := c.Devices()
	if err != nil {
		return Connected{}, err
	}
	for _, d := range devices {
		if d.Serial == endpoint {
			return Connected{Endpoint: endpoint, State: d.State, Devices: devices}, nil
		}
	}
	return Connected{}, fault.New(fault.Connection, "Wireless ADB did not connect; check the address/port and enable wireless ADB on the device / 无线 ADB 未连接，请核对地址和端口，并在设备上开启无线 ADB")
}

// Disconnect detaches the listed wireless ADB device SERIAL and requires it gone from the list.
func (c *Client) Disconnect(serial string) (Connected, error) {
	listed := func(devices []Device) bool {
		for _, d := range devices {
			if d.Serial == serial {
				return true
			}
		}
		return false
	}
	if !WirelessSerial(serial) {
		return Connected{}, fault.New(fault.Invalid, "Select a connected wireless ADB device / 请选择列表中已连接的无线 ADB 设备")
	}
	devices, err := c.Devices()
	if err != nil {
		return Connected{}, err
	}
	if !listed(devices) {
		return Connected{}, fault.New(fault.Invalid, "Select a connected wireless ADB device / 请选择列表中已连接的无线 ADB 设备")
	}
	if _, err := c.Call(10*time.Second, true, "disconnect", serial); err != nil {
		if fault.Of(err) == fault.CommandTimeout {
			return Connected{}, fault.New(fault.Connection, "Disconnect timed out; refresh the device list / 断开连接超时，请刷新设备列表")
		}
		return Connected{}, err
	}
	if devices, err = c.Devices(); err != nil {
		return Connected{}, err
	}
	if listed(devices) {
		return Connected{}, fault.New(fault.Connection, "Wireless ADB is still connected; refresh and retry / 无线 ADB 仍然连接，请刷新后重试")
	}
	return Connected{Endpoint: serial, Devices: devices}, nil
}
