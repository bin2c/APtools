//! Isolated smoke test. No game, user profile, remote service or desktop input.
#[allow(dead_code)]
#[path = "../src/cloud_player.rs"]
mod cloud_player;
use std::time::Duration;
use tauri::{webview::WebviewBuilder, LogicalPosition, LogicalSize, WebviewUrl};
fn main() {
    let mut ctx = tauri::generate_context!();
    ctx.config_mut().app.windows.clear();
    tauri::Builder::default().setup(|app|{
        let w=tauri::window::WindowBuilder::new(app,"test-host").visible(false).inner_size(1000.,600.).build()?;
        let profile=std::env::temp_dir().join(format!("aptools-smoke-{}",uuid::Uuid::new_v4()));
        let child=WebviewBuilder::new("cloud-player",WebviewUrl::External("about:blank".parse()?)).data_directory(profile);
        let v=w.add_child(child,LogicalPosition::new(0.,0.),LogicalSize::new(960.,540.))?;
        let handle=app.handle().clone();
        std::thread::spawn(move ||{
            let outcome=(|| -> Result<(),String>{
                std::thread::sleep(Duration::from_secs(2));
                v.eval("document.body.innerHTML='<canvas width=960 height=540></canvas>';document.body.style.margin='0';let c=document.querySelector('canvas').getContext('2d');function paint(color){c.fillStyle=color;c.fillRect(0,0,960,540)}paint('blue');window.onkeydown=e=>{if(e.code==='KeyW')paint('red')};window.onmousedown=e=>paint('lime');").map_err(|e|e.to_string())?;
                if std::env::var_os("APTOOLS_TEST_VIDEO").is_some() {
                    v.eval("const src=document.querySelector('canvas');let vid=document.createElement('video');vid.width=960;vid.height=540;vid.muted=true;vid.autoplay=true;vid.srcObject=src.captureStream(24);src.style.display='none';document.body.appendChild(vid);vid.play();setInterval(()=>c.fillRect(0,0,5,5),80);").map_err(|e|e.to_string())?;
                }
                std::thread::sleep(Duration::from_millis(1200));
                v.set_position(LogicalPosition::new(-16000.,0.)).map_err(|e|e.to_string())?;
                let endpoint=cloud_player::channel(&handle)?;
                let root=std::path::Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
                let result=std::process::Command::new("python").current_dir(root).args(["-B","-X","utf8","-c",r#"
from engine.automation.backends.cloud_player import CloudChannel,CloudSource,CloudInput
import sys,time
ch=CloudChannel(sys.argv[1])
src=CloudSource(ch)
src.start()
keys=CloudInput(ch,{'W':87})
def expect(n):
    time.sleep(.25)
    f=src.grab()
    assert f is not None
    p=f.image[f.height//2,f.width//2]
    print(f.width,f.height,p,flush=True)
    assert p[n]>200 and sum(map(int,p))<350
expect(0)
keys.tap_key('W')
expect(2)
keys.click_normalized(.5,.5)
expect(1)
keys.close()
src.close()
"#,&endpoint]).status().map_err(|e|e.to_string())?;
                if !result.success(){return Err("WebView2 smoke failed".into())}
                Ok(())
            })();
            println!("cloud smoke: {outcome:?}");
            handle.exit(if outcome.is_ok(){0}else{1});
        });
        Ok(())
    }).run(ctx).unwrap()
}
