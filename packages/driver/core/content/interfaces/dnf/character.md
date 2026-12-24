# DNF 业务契约 · character

静态契约目录。能力、版本、范围和证据以目标实例协商为准。

权威定义位于 contracts/character.json。先读取 `dnf.contracts`。

| 类型 | 标识 | 版本 | 参数 | 用途 |
| --- | --- | --- | --- | --- |
| action | `character.open_confirmation` | 1.0 | `job`、`name`、`windowRef` | 核对当前职业、名称和校验结果后打开创建确认，不提交角色。 |
| action | `character.prepare_name` | 1.0 | `job`、`name`、`windowRef` | 准备职业和名称并发起重名检查。停在名称检查阶段，不打开创建确认。 |
| action | `character.return_to_roster` | 1.0 | `node` | 从当前菜单请求返回角色选择页，不选择角色。 |
| action | `character.return_to_selection` | 1.0 | `expectedCharacter` | 核对城镇中的当前角色后请求返回角色选择页，是否抵达另行读回。 |
| action | `character.select` | 1.0 | `index`、`key`、`name`、`page` | 核对名册页、显示位置、选择键和角色名后选择一次，不自动创建角色。 |
| action | `character.select` | 1.2 | `name`、`slot`? | 按当前完整名册中的唯一姓名发起选角。可额外核对槽位，槽位不消除重名歧义。投递后独立读回实际入城角色。 |
| action | `character.submit_creation` | 1.1 | `grow`、`job`、`name`、`windowRef` | 核对当前确认窗口、名称、职业和转职后单次提交。创建结果独立重读名册。 |
| event | `scene.changed` | 1.0 | `{}` | 观察场景切换。 |
| event | `scene.character_entered` | 1.0 | `{}` | 观察到角色进入场景。 |
| event | `scene.character_select_ready` | 1.0 | `{}` | 选角界面就绪。 |
| query | `character.creation` | 1.1 | `{}` | 读取当前创角表单、职业、命名和确认状态。表单或弹窗变化后须重新读取引用。 |
| query | `character.current` | 1.0 | `{}` | 读取当前场景和已确认的角色名，选角时可为空。 |
| query | `character.roster` | 1.0 | `{}` | 读取名册当前页，区分显示位置和实际选择键。 |
| query | `character.roster` | 1.1 | `{}` | 读取当前就绪名册的已占用槽位和姓名。未列出的编号不能推断为空槽，不推算显示页和行号。 |
