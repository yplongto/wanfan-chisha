async function callRoom(action, data) {
  if (typeof wx === 'undefined' || !wx.cloud) {
    const error = new Error('共享菜单需要启用微信云开发。')
    error.code = 'CLOUD_REQUIRED'
    throw error
  }

  let response
  try {
    response = await wx.cloud.callFunction({ name: 'menuRoom', data: { ...data, action } })
  } catch (_) {
    const error = new Error('暂时无法连接共享菜单，请稍后重试。')
    error.code = 'ROOM_UNAVAILABLE'
    throw error
  }

  const result = response?.result
  if (!result || !('room' in result) || result.error) {
    const error = new Error(result?.error || '无法读取共享菜单。')
    error.code = result?.code || 'ROOM_UNAVAILABLE'
    throw error
  }
  return result.room
}

module.exports = {
  createRoom: data => callRoom('create', data),
  createMenu: data => callRoom('createMenu', data),
  listMenus: () => callRoom('listMenus', {}),
  renameMenu: data => callRoom('renameMenu', data),
  deleteMenu: code => callRoom('deleteMenu', { code }),
  joinRoom: data => callRoom('join', data),
  getOwnedMenu: () => callRoom('getOwnedMenu', {}),
  deleteAccount: () => callRoom('deleteAccount', {}),
  getRoom: code => callRoom('get', { code }),
  getFridge: data => callRoom('getFridge', data),
  changeFridge: data => callRoom('changeFridge', data),
  addDish: data => callRoom('add', data),
  updateDish: data => callRoom('update', data),
  setPinned: data => callRoom('setPinned', data),
  applyPlan: data => callRoom('applyPlan', data),
  removeDish: data => callRoom('remove', data)
}
